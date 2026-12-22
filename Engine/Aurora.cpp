// Aurora 0.36.0: bounded numeric pipelines and local integer arithmetic edits.
#include "llvm/ADT/DenseMap.h"
#include "llvm/ADT/STLExtras.h"
#include "llvm/ADT/StringExtras.h"
#include "llvm/ADT/SmallVector.h"
#include "llvm/Analysis/ValueTracking.h"
#include "llvm/IR/Constants.h"
#include "llvm/IR/Dominators.h"
#include "llvm/IR/IRBuilder.h"
#include "llvm/IR/InstIterator.h"
#include "llvm/IR/IntrinsicInst.h"
#include "llvm/IR/NoFolder.h"
#include "llvm/IR/Operator.h"
#include "llvm/IR/ValueHandle.h"
#include "llvm/IR/Verifier.h"
#include "llvm/Passes/PassBuilder.h"
#include "llvm/Passes/PassPlugin.h"
#include "llvm/Support/MemoryBuffer.h"
#include "llvm/Transforms/Scalar/Reg2Mem.h"
#include "llvm/Transforms/Utils/Cloning.h"
#include "llvm/Transforms/Utils/LowerSwitch.h"
#include "llvm/Transforms/Utils/PromoteMemToReg.h"
#include <algorithm>
#include <array>
#include <cstdint>
#include <cstdlib>
#include <cxxabi.h>
#include <iterator>
#include <memory>
#include <optional>
#include <random>
#include <string>
using namespace llvm;

// Host runtime only; the generated object does not link a demangler.
// ABI: swiftlang/swift, stdlib/public/runtime/Demangle.cpp.
extern "C" char *swift_demangle(const char *, size_t, char *, size_t *, uint32_t);

namespace {
// The contract is on the emitted ABI, not the source spelling of Optional or
// tuples.
bool scalar(Type *T) {
  return (T->isIntegerTy() && T->getIntegerBitWidth() <= 128) ||
         T->isFloatTy() || T->isDoubleTy();
}

// Only accept fixed-width register values. Boolean masks may flow through
// comparisons and selects but are not integer substitution candidates.
bool fixedLanes(Type *T) {
  auto *V = dyn_cast<FixedVectorType>(T);
  if (!V)
    return false;
  unsigned N = V->getNumElements();
  if (N < 2 || N > 16)
    return false;
  Type *E = V->getElementType();
  if (E->isIntegerTy(1))
    return true;
  if (!(E->isIntegerTy(8) || E->isIntegerTy(16) || E->isIntegerTy(32) ||
        E->isIntegerTy(64) || E->isFloatTy() || E->isDoubleTy()))
    return false;
  return N * E->getScalarSizeInBits() <= 128;
}

bool unsupportedVector(Type *T) { return T->isVectorTy() && !fixedLanes(T); }

// Apply the same bounds even when the function returns a scalar or void.
// In particular, a vector store must not bypass the local-mode gate.
bool hasUnsupportedVector(Function &F) {
  if (unsupportedVector(F.getReturnType()) ||
      llvm::any_of(F.args(),
                   [](Argument &A) { return unsupportedVector(A.getType()); }))
    return true;
  for (Instruction &I : instructions(F)) {
    if (unsupportedVector(I.getType()))
      return true;
    for (Value *V : I.operands())
      if (unsupportedVector(V->getType()))
        return true;
  }
  return false;
}

bool numeric(Type *T) {
  if (scalar(T) || fixedLanes(T))
    return true;
  auto *S = dyn_cast<StructType>(T);
  return S && !S->isOpaque() && S->getNumElements() &&
         S->getNumElements() <= 4 && llvm::all_of(S->elements(), scalar);
}

// These are supported data operations, not substitution candidates.
// Whitelist exact LLVM IDs and bound the types in both numeric and local
// functions. In particular, a mask or an unusual scalar width is not a
// data lane, and a reduction must return one element of its input vector.
bool integerBuiltin(const IntrinsicInst &II) {
  bool Reduction = false, ZeroPolicy = false;
  switch (II.getIntrinsicID()) {
  case Intrinsic::vector_reduce_add:
  case Intrinsic::vector_reduce_mul:
  case Intrinsic::vector_reduce_and:
  case Intrinsic::vector_reduce_or:
  case Intrinsic::vector_reduce_xor:
  case Intrinsic::vector_reduce_smin:
  case Intrinsic::vector_reduce_smax:
  case Intrinsic::vector_reduce_umin:
  case Intrinsic::vector_reduce_umax:
    Reduction = true;
    break;
  case Intrinsic::ctlz:
  case Intrinsic::cttz:
    ZeroPolicy = true;
    break;
  case Intrinsic::ctpop:
  case Intrinsic::bitreverse:
  case Intrinsic::bswap:
    break;
  default:
    return false;
  }
  if (II.arg_size() != (ZeroPolicy ? 2u : 1u))
    return false;
  Type *Input = II.getArgOperand(0)->getType();
  Type *Lane = Input->getScalarType();
  if (!(Lane->isIntegerTy(8) || Lane->isIntegerTy(16) ||
        Lane->isIntegerTy(32) || Lane->isIntegerTy(64)) ||
      unsupportedVector(Input))
    return false;
  if (Reduction)
    return fixedLanes(Input) && II.getType() == Lane;
  if (ZeroPolicy && (!isa<ConstantInt>(II.getArgOperand(1)) ||
                     !II.getArgOperand(1)->getType()->isIntegerTy(1)))
    return false;
  return II.getType() == Input;
}

bool numericIntrinsic(const IntrinsicInst &II) {
  switch (II.getIntrinsicID()) {
  case Intrinsic::sadd_with_overflow:
  case Intrinsic::uadd_with_overflow:
  case Intrinsic::ssub_with_overflow:
  case Intrinsic::usub_with_overflow:
  case Intrinsic::smul_with_overflow:
  case Intrinsic::umul_with_overflow:
  case Intrinsic::sadd_sat:
  case Intrinsic::uadd_sat:
  case Intrinsic::ssub_sat:
  case Intrinsic::usub_sat:
  case Intrinsic::smin:
  case Intrinsic::smax:
  case Intrinsic::umin:
  case Intrinsic::umax:
  case Intrinsic::fabs:
  case Intrinsic::sqrt:
  case Intrinsic::abs:
  case Intrinsic::minnum:
  case Intrinsic::maxnum:
  case Intrinsic::minimum:
  case Intrinsic::maximum:
  case Intrinsic::expect:
  case Intrinsic::expect_with_probability:
    return true;
  default:
    return integerBuiltin(II);
  }
}

// An empty reason means all operations belong to the supported numeric subset.
// Preserve checked arithmetic, including Swift's trap on a failed precondition.
StringRef rejection(Function &F, bool AllowDirectSites = false) {
  if (F.isDeclaration())
    return "declaration";
  if (F.isVarArg() || F.hasFnAttribute(Attribute::Naked) || F.hasOptNone() ||
      F.hasFnAttribute(Attribute::StrictFP) || F.hasPersonalityFn())
    return "attributes-or-ABI";
  if (F.size() > 128 || F.getInstructionCount() > 1024)
    return "size-limit";
  if (hasUnsupportedVector(F))
    return "unsupported-vector";
  if (!numeric(F.getReturnType()))
    return "return-type";
  unsigned SwitchCases = 0;
  for (BasicBlock &BB : F) {
    if (BB.hasAddressTaken())
      return "address-taken";
    for (Instruction &I : BB) {
      if (auto *SW = dyn_cast<SwitchInst>(&I)) {
        SwitchCases += SW->getNumCases();
        if (SwitchCases > 64)
          return "switch-limit";
        continue;
      }
      if (isa<BranchInst, ReturnInst>(I))
        continue;
      if (isa<UnreachableInst>(I)) {
        auto *Prev = dyn_cast_or_null<IntrinsicInst>(I.getPrevNode());
        if (!Prev || Prev->getIntrinsicID() != Intrinsic::trap)
          return "unreachable";
        continue;
      }
      if (auto *Call = dyn_cast<CallInst>(&I)) {
        if (Call->isMustTailCall() || Call->hasOperandBundles() ||
            Call->isConvergent() || Call->isStrictFP())
          return "call-attributes";
        auto *II = dyn_cast<IntrinsicInst>(Call);
        if (!II) {
          if (AllowDirectSites)
            continue; // Each direct site is checked separately below.
          return "non-intrinsic-call";
        }
        if (II->getIntrinsicID() == Intrinsic::trap) {
          if (!isa_and_nonnull<UnreachableInst>(I.getNextNode()))
            return "trap-layout";
          continue;
        }
        if (!numericIntrinsic(*II))
          return "unsupported-intrinsic";
        if (!numeric(II->getType()))
          return "intrinsic-result";
        for (Value *V : II->args())
          if (!scalar(V->getType()) && !fixedLanes(V->getType()))
            return "intrinsic-argument";
        continue;
      }
      if (!isa<PHINode, BinaryOperator, ICmpInst, FCmpInst, SelectInst,
               CastInst, FreezeInst, UnaryOperator, ExtractValueInst,
               InsertValueInst, ExtractElementInst, InsertElementInst,
               ShuffleVectorInst>(I))
        return I.getOpcodeName();
      if (!numeric(I.getType()))
        return "instruction-result";
      for (Value *V : I.operands())
        if (!numeric(V->getType()))
          return "operand-type";
    }
  }
  return {};
}

// Share one opcode table between selection, reporting and the work list.
// Zero means no explicit filter; an empty user-supplied list is an error.
constexpr struct {
  unsigned Opcode;
  const char *Name;
} SubOps[] = {{Instruction::Add, "add"}, {Instruction::Sub, "sub"},
              {Instruction::Mul, "mul"}, {Instruction::And, "and"},
              {Instruction::Or, "or"},   {Instruction::Xor, "xor"}};

static unsigned subBit(unsigned Opcode) {
  for (unsigned I = 0; I < std::size(SubOps); ++I)
    if (SubOps[I].Opcode == Opcode)
      return 1u << I;
  return 0;
}

bool readSubOps(StringRef Text, unsigned &Filter) {
  if (Filter || Text.empty())
    return false;
  SmallVector<StringRef, 6> Names;
  Text.split(Names, '+', std::size(SubOps), true);
  unsigned Mask = 0;
  for (StringRef Name : Names) {
    auto *Op =
        llvm::find_if(SubOps, [Name](auto Item) { return Item.Name == Name; });
    if (Op == std::end(SubOps) || (Mask & subBit(Op->Opcode)))
      return false;
    Mask |= subBit(Op->Opcode);
  }
  Filter = Mask;
  return true;
}

std::string describeSubOps(unsigned Mask) {
  std::string Text;
  for (const auto &Op : SubOps) {
    if (!(Mask & subBit(Op.Opcode)))
      continue;
    if (!Text.empty())
      Text += '+';
    Text += Op.Name;
  }
  return Text.empty() ? "none" : Text;
}

unsigned eligibleSubBit(const BinaryOperator &Op) {
  Type *T = Op.getType();
  if (T->isVectorTy()) {
    Type *Lane = T->getScalarType();
    if (!fixedLanes(T) || !Lane->isIntegerTy() || Lane->isIntegerTy(1))
      return 0;
  } else if (!T->isIntegerTy() || !scalar(T))
    return 0;
  if (isa<OverflowingBinaryOperator>(Op) &&
      (Op.hasNoSignedWrap() || Op.hasNoUnsignedWrap()))
    return 0;
  if (Op.getOpcode() == Instruction::Or &&
      cast<PossiblyDisjointInst>(&Op)->isDisjoint())
    return 0;
  return subBit(Op.getOpcode());
}

unsigned eligibleSubOps(Function &F) {
  unsigned Mask = 0;
  for (Instruction &I : instructions(F))
    if (auto *Op = dyn_cast<BinaryOperator>(&I))
      Mask |= eligibleSubBit(*Op);
  return Mask;
}

// Local arithmetic edits do not need a control-flow or ABI rewrite. Keep the
// broader numeric pipeline unavailable for functions with side effects.
StringRef localRejection(Function &F, bool RequireSub = true) {
  if (F.isDeclaration() || F.isVarArg() || F.hasFnAttribute(Attribute::Naked) ||
      F.hasOptNone() || F.hasFnAttribute(Attribute::StrictFP) ||
      F.hasPersonalityFn() || F.size() > 128 ||
      F.getInstructionCount() > 1024 ||
      !(numeric(F.getReturnType()) || F.getReturnType()->isVoidTy()) ||
      (F.getCallingConv() != CallingConv::C &&
       F.getCallingConv() != CallingConv::Swift))
    return "attributes-size-or-ABI";
  if (hasUnsupportedVector(F))
    return "unsupported-vector";
  for (const auto &A : F.args())
    if (A.hasAttribute(Attribute::SwiftError) ||
        A.hasAttribute(Attribute::SwiftAsync))
      return "swift-async-or-error";

  bool Candidate = false, Mixed = false;
  unsigned Cases = 0;
  for (auto &BB : F) {
    if (BB.hasAddressTaken() || BB.isEHPad())
      return "address-or-EH";
    for (auto &I : BB) {
      if (auto *Op = dyn_cast<BinaryOperator>(&I)) {
        Candidate |= eligibleSubBit(*Op) != 0;
      } else if (auto *L = dyn_cast<LoadInst>(&I)) {
        if (!L->isSimple())
          return L->isAtomic() ? "atomic" : "volatile";
        Mixed = true;
      } else if (auto *S = dyn_cast<StoreInst>(&I)) {
        if (!S->isSimple())
          return S->isAtomic() ? "atomic" : "volatile";
        Mixed = true;
      } else if (auto *C = dyn_cast<CallInst>(&I)) {
        if (!C->getCalledFunction() || C->isInlineAsm())
          return "indirect-or-asm";
        if (C->isMustTailCall() || C->isConvergent() ||
            C->hasOperandBundles() || C->isStrictFP() ||
            C->getFunctionType()->isVarArg() ||
            (C->getCallingConv() != CallingConv::C &&
             C->getCallingConv() != CallingConv::Swift))
          return "call-attributes";
        for (unsigned i = 0; i < C->arg_size(); ++i)
          if (C->paramHasAttr(i, Attribute::SwiftAsync) ||
              C->paramHasAttr(i, Attribute::SwiftError))
            return "swift-async-or-error";
        if (auto *II = dyn_cast<IntrinsicInst>(C)) {
          auto ID = II->getIntrinsicID();
          if (ID == Intrinsic::trap) {
            if (!isa_and_nonnull<UnreachableInst>(I.getNextNode()))
              return "trap-layout";
          } else if (!numericIntrinsic(*II) && ID != Intrinsic::lifetime_start &&
                     ID != Intrinsic::lifetime_end)
            return "intrinsic";
        } else
          Mixed = true;
      } else if (auto *SW = dyn_cast<SwitchInst>(&I)) {
        Cases += SW->getNumCases();
        if (Cases > 64)
          return "switch-limit";
      } else if (isa<UnreachableInst>(I)) {
        auto *Prev = dyn_cast_or_null<IntrinsicInst>(I.getPrevNode());
        if (!Prev || Prev->getIntrinsicID() != Intrinsic::trap)
          return "unreachable";
      } else if (!isa<ReturnInst, BranchInst, GetElementPtrInst, PHINode,
                      ICmpInst, FCmpInst, SelectInst, CastInst, FreezeInst,
                      AllocaInst, UnaryOperator, ExtractValueInst,
                      InsertValueInst, ExtractElementInst, InsertElementInst,
                      ShuffleVectorInst>(I))
        return I.getOpcodeName();
    }
  }
  if (!Mixed)
    return "not-a-mixed-function";
  if (RequireSub && !Candidate)
    return "no-eligible-integer-op";
  return {};
}

// Preserve each call, its exact overload, and ctlz/cttz's immarg even
// when an arithmetic producer feeding the operation changes. Capture the
// original identities before editing; never dereference an erased call.
using BuiltinTrace = SmallVector<std::array<const Value *, 3>, 8>;
BuiltinTrace integerBuiltins(Function &F) {
  BuiltinTrace Calls;
  for (Instruction &I : instructions(F))
    if (auto *II = dyn_cast<IntrinsicInst>(&I); II && integerBuiltin(*II))
      Calls.push_back({II, II->getCalledOperand(),
                       II->arg_size() == 2 ? II->getArgOperand(1) : nullptr});
  return Calls;
}

// Within a local edit these objects must retain their identity and order.
// A store's data operand can refer to a new expression, not a new destination.
using Shape = SmallVector<const Value *, 32>;
Shape protectedShape(Function &F) {
  Shape S;
  for (auto &BB : F) {
    S.push_back(&BB);
    for (auto &I : BB) {
      if (isa<BinaryOperator>(I))
        continue;
      S.push_back(&I);
      if (auto *C = dyn_cast<CallInst>(&I))
        S.push_back(C->getCalledOperand());
      if (auto *L = dyn_cast<LoadInst>(&I))
        S.push_back(L->getPointerOperand());
      if (auto *W = dyn_cast<StoreInst>(&I))
        S.push_back(W->getPointerOperand());
      if (I.isTerminator())
        for (unsigned i = 0; i < I.getNumSuccessors(); ++i)
          S.push_back(I.getSuccessor(i));
    }
  }
  return S;
}

// Use each operand once, including undef. Don't transfer wrap/disjoint flags
// to expressions for which the corresponding flags would not be valid.
unsigned substitute(Function &F, unsigned &VectorSub, unsigned Filter) {
  SmallVector<BinaryOperator *> Work;
  for (Instruction &I : instructions(F))
    if (auto *Op = dyn_cast<BinaryOperator>(&I);
        Op && (eligibleSubBit(*Op) & (Filter ? Filter : ~0u)))
      Work.push_back(Op);
  unsigned Count = 0;
  for (auto *Op : Work) {
    IRBuilder<NoFolder> B(Op);
    Value *L = Op->getOperand(0), *R = Op->getOperand(1), *New;
    switch (Op->getOpcode()) {
    case Instruction::Add:
    case Instruction::Sub:
      New = Op->getOpcode() == Instruction::Add
                ? B.CreateSub(L, B.CreateNeg(R))
                : B.CreateAdd(L, B.CreateNeg(R));
      break;
    case Instruction::Mul:
      // In each fixed-width lane (-a)*(-b) == a*b modulo 2^width.
      // No new wrap assumptions, no extra uses and no signed abs(INT_MIN).
      New = B.CreateMul(B.CreateNeg(L), B.CreateNeg(R));
      break;
    case Instruction::And:
      New = B.CreateNot(B.CreateOr(B.CreateNot(L), B.CreateNot(R)));
      break;
    case Instruction::Or:
      New = B.CreateNot(B.CreateAnd(B.CreateNot(L), B.CreateNot(R)));
      break;
    case Instruction::Xor:
      New = B.CreateXor(B.CreateNot(L), B.CreateNot(R));
      break;
    default:
      continue;
    }
    VectorSub += Op->getType()->isVectorTy();
    Op->replaceAllUsesWith(New);
    Op->eraseFromParent();
    ++Count;
  }
  return Count;
}

// A split count is a maximum per original block, not a recursion depth.
// Keep PHIs together and at least one non-terminator in every partition.
constexpr unsigned MaxSplitCount = 10;
constexpr unsigned MaxNewBlocks = 256;

bool readSplitCount(StringRef Text, std::optional<unsigned> &Count) {
  unsigned Value;
  if (Count || Text.empty() || Text.front() == '0' ||
      Text.getAsInteger(10, Value) || Value < 1 || Value > MaxSplitCount)
    return false;
  Count = Value;
  return true;
}

// Never move an entry alloca into a successor: doing so could turn a
// static stack slot into a dynamic allocation. Keep all PHIs together.
BasicBlock::iterator partitionStart(BasicBlock &BB) {
  auto Start = BB.getFirstNonPHIIt();
  for (Instruction &I : BB)
    if (isa<AllocaInst>(I))
      Start = std::next(I.getIterator());
  return Start;
}

// Local splitting is an independent capability, not a relaxation of the
// arithmetic rules. Require ordinary numeric memory and a real cut point.
StringRef localSplitRejection(Function &F) {
  if (StringRef Reason = localRejection(F, false); !Reason.empty())
    return Reason;
  bool Memory = false, HasCut = false;
  for (auto &BB : F) {
    HasCut |= std::distance(partitionStart(BB), BB.getTerminator()->getIterator()) >= 2;
    for (Instruction &I : BB) {
      Type *T = nullptr;
      if (auto *L = dyn_cast<LoadInst>(&I))
        T = L->getType();
      if (auto *S = dyn_cast<StoreInst>(&I))
        T = S->getValueOperand()->getType();
      if (T && numeric(T))
        Memory = true;
    }
  }
  if (!Memory)
    return "no-numeric-memory";
  return HasCut ? StringRef() : StringRef("no-split-point");
}

// Compare all instruction and operand identities after contracting ONLY
// the fresh single-predecessor fallthroughs. A PHI edge is identified by
// its original predecessor terminator, which moves with the suffix.
Shape partitionShape(Function &F, ArrayRef<BasicBlock *> Parts = {}) {
  Shape S;
  BasicBlock *Continuation = nullptr;
  for (auto &BB : F) {
    if (&BB != Continuation)
      S.push_back(&BB);
    Continuation = nullptr;
    for (auto &I : BB) {
      if (!Parts.empty() && I.isTerminator() && BB.getNextNode() == Parts.front()) {
        auto *Br = dyn_cast<BranchInst>(&I);
        if (!Br || !Br->isUnconditional() || Br->getSuccessor(0) != Parts.front() ||
            Parts.front()->getSinglePredecessor() != &BB)
          return {};
        Continuation = Parts.front();
        Parts = Parts.drop_front();
        continue;
      }
      S.push_back(&I);
      for (Value *V : I.operands())
        S.push_back(V);
      if (auto *Phi = dyn_cast<PHINode>(&I))
        for (auto *Pred : Phi->blocks())
          S.push_back(Pred->getTerminator());
    }
  }
  if (!Parts.empty() || Continuation)
    return {};
  return S;
}

std::optional<unsigned> splitBlocks(Function &F, unsigned Limit,
                                    SmallVectorImpl<BasicBlock *> *Added = nullptr) {
  SmallVector<Instruction *> Cuts;
  for (BasicBlock &BB : F) {
    auto First = partitionStart(BB);
    unsigned N = std::distance(First, BB.getTerminator()->getIterator());
    if (N < 2)
      continue;
    unsigned Parts = std::min(N, Limit + 1);
    if (Cuts.size() + Parts - 1 > MaxNewBlocks)
      return std::nullopt;
    // The default (Limit=1) retains the original midpoint convention.
    for (unsigned K = 1; K < Parts; ++K)
      Cuts.push_back(&*std::next(First, K * N / Parts));
  }
  // LLVM updates successor PHIs when each original suffix moves.
  for (auto *I : Cuts) {
    auto *Part = I->getParent()->splitBasicBlock(I->getIterator(), "aurora.part");
    if (Added)
      Added->push_back(Part);
  }
  return Cuts.size();
}

unsigned flatten(Function &F, FunctionAnalysisManager &AM, unsigned Seed) {
  if (F.size() < 2)
    return 0;
  // Remove PHIs and cross-block SSA uses before changing predecessor sets.
  AM.invalidate(F, PreservedAnalyses::none());
  auto PA = LowerSwitchPass().run(F, AM);
  AM.invalidate(F, PA);
  RegToMemPass().run(F, AM);
  AM.invalidate(F, PreservedAnalyses::none());
  auto &Ctx = F.getContext();
  BasicBlock *Entry = &F.getEntryBlock();
  SmallVector<BasicBlock *> Cases;
  for (auto &BB : F)
    if (&BB != Entry)
      Cases.push_back(&BB);
  std::mt19937 RNG(Seed);
  for (size_t I = Cases.size(); I > 1; --I)
    std::swap(Cases[I - 1], Cases[RNG() % I]);

  auto *Hub =
      BasicBlock::Create(Ctx, "aurora.dispatch", &F, Entry->getNextNode());
  auto *Bad = BasicBlock::Create(Ctx, "aurora.invalid", &F);
  IRBuilder<>(Bad).CreateUnreachable();
  IRBuilder<> B(Hub);
  auto *State = B.CreatePHI(B.getInt32Ty(), Cases.size() + 1, "aurora.state");
  auto *Switch = B.CreateSwitch(State, Bad, Cases.size());
  DenseMap<BasicBlock *, ConstantInt *> IDs;
  for (auto *BB : Cases) {
    auto *ID = B.getInt32(IDs.size() + 1);
    IDs[BB] = ID;
    Switch->addCase(ID, BB);
  }
  Cases.push_back(Entry);
  for (auto *BB : Cases) {
    auto *Br = dyn_cast<BranchInst>(BB->getTerminator());
    if (!Br)
      continue; // return
    IRBuilder<> At(Br);
    Value *Next = IDs.lookup(Br->getSuccessor(0));
    if (Br->isConditional())
      Next = At.CreateSelect(Br->getCondition(), Next,
                             IDs.lookup(Br->getSuccessor(1)));
    State->addIncoming(Next, BB);
    At.CreateBr(Hub);
    Br->eraseFromParent();
  }
  return Switch->getNumCases();
}

// The numeric gate forbids pre-existing allocas. Rebuild scalar SSA after
// changing predecessors without retaining any reg2mem scratch slots in the IR.
unsigned restoreSSA(Function &F) {
  SmallVector<AllocaInst *> Slots;
  for (auto &I : F.getEntryBlock())
    if (auto *A = dyn_cast<AllocaInst>(&I); A && isAllocaPromotable(A))
      Slots.push_back(A);
  if (Slots.empty())
    return 0;
  DominatorTree DT(F);
  PromoteMemToReg(Slots, DT);
  return Slots.size();
}

bool isMethodLabel(StringRef Name) {
  return (Name.starts_with("+[") || Name.starts_with("-[")) &&
         Name.ends_with("]") && Name.contains(' ');
}

// Keep public linkage, metadata and the calling convention on the original
// entry point. No indirection or runtime lookup is required.
bool canWrap(Function &F) {
  if (F.getSubprogram() || F.hasPersonalityFn() ||
      F.hasFnAttribute(Attribute::AlwaysInline) ||
      (F.getCallingConv() != CallingConv::C &&
       F.getCallingConv() != CallingConv::Swift))
    return false;
  // Clang supplies self and _cmd on an Objective-C method. Only accept
  // unused receiver/selector slots on a local numeric method; forward both.
  StringRef Label = F.getName();
  bool Method = F.hasInternalLinkage() && F.getCallingConv() == CallingConv::C &&
                Label.consume_front("\1") && isMethodLabel(Label) &&
                F.arg_size() >= 2 && F.getArg(0)->getType()->isPointerTy() &&
                F.getArg(1)->getType()->isPointerTy() &&
                F.getArg(0)->use_empty() && F.getArg(1)->use_empty();
  for (Argument &A : F.args()) {
    if (Method && A.getArgNo() < 2)
      continue;
    if (!numeric(A.getType()) &&
        !(A.hasAttribute(Attribute::SwiftSelf) && A.use_empty()))
      return false;
  }
  return true;
}

void wrap(Function &F) {
  auto &C = F.getContext();
  auto *Body = Function::Create(
      F.getFunctionType(), GlobalValue::InternalLinkage, F.getAddressSpace(),
      F.getName() + ".aurora", F.getParent());
  Body->setCallingConv(F.getCallingConv());
  Body->setAttributes(F.getAttributes());
  Body->addFnAttr(Attribute::NoInline);
  SmallVector<Value *> Args;
  SmallVector<AttributeSet> ArgAttrs;
  for (Argument &A : F.args()) {
    Args.push_back(&A);
    ArgAttrs.push_back(F.getAttributes().getParamAttrs(A.getArgNo()));
    A.replaceAllUsesWith(Body->getArg(A.getArgNo()));
  }
  Body->splice(Body->end(), &F);
  IRBuilder<> B(BasicBlock::Create(C, "entry", &F));
  auto *Call = B.CreateCall(Body, Args);
  Call->setCallingConv(F.getCallingConv());
  Call->setAttributes(AttributeList::get(
      C, AttributeSet(), F.getAttributes().getRetAttrs(), ArgAttrs));
  B.CreateRet(Call);
}

// Apple IR prefixes Objective-C method labels with an assembler-name
// sentinel. Accept the exact printable method spelling, never a selector
// substring. A collision between two spellings is not a unique selection.
Function *lookupTarget(Module &M, StringRef Name) {
  auto *Exact = M.getFunction(Name);
  if (!isMethodLabel(Name))
    return Exact;
  auto *Method = M.getFunction((Twine("\1") + Name).str());
  if (Method && Exact)
    return nullptr;
  return Method ? Method : Exact;
}

// The query and selector must present the exact same spelling. Keep
// --only separate: a raw symbol must never fall back to a signature.
std::string displaySignature(StringRef Name) {
  bool Swift = Name.starts_with("$s") || Name.starts_with("$S");
  if ((!Swift && !Name.starts_with("_Z")) || Name.contains('\0') ||
      Name.contains('\n') || Name.contains('\t') || Name.contains('\r'))
    return {};
  auto Raw = Name.str();
  char *Decoded = Swift ? swift_demangle(Raw.c_str(), Raw.size(), nullptr, nullptr, 0)
                        : abi::__cxa_demangle(Raw.c_str(), nullptr, nullptr, nullptr);
  if (!Decoded)
    return {};
  std::string Text(Decoded);
  std::free(Decoded);
  if (Text == Raw || Text.find_first_of("\t\r\n") != std::string::npos)
    return {};
  return Text;
}

// A peer translation unit need not contain the requested signature.
// Keep "not present here" distinct from an ambiguous match.
bool findSignature(Module &M, StringRef Text, Function *&Found, StringRef Phase = {}) {
  Found = nullptr;
  // Only the library driver requests saved evidence. Record the actual
  // lookup, including ineligible overloads, not a second frontend build.
  const bool Trace = !Phase.empty() && std::getenv("AURORA_LIBRARY_EVIDENCE");
  unsigned Count = 0;
  if (!Text.empty())
    for (auto &F : M) {
      if (F.isDeclaration())
        continue;
      auto Label = displaySignature(F.getName());
      if (Trace && !Label.empty()) {
        errs() << "Aurora labels " << Phase << " " << toHex(F.getName())
               << " " << toHex(Label) << "\n";
        ++Count;
      }
      if (Label != Text)
        continue;
      if (Found) {
        M.getContext().emitError("ambiguous signature; use --only with an IR symbol");
        return false;
      }
      Found = &F;
    }
  // A zero count is meaningful: a C peer may have no demangled names.
  if (Trace)
    errs() << "Aurora labels " << Phase << " count=" << Count << "\n";
  return true;
}

Function *lookupSignature(Module &M, StringRef Text) {
  Function *Found = nullptr;
  if (!findSignature(M, Text, Found))
    return nullptr;
  if (!Found)
    M.getContext().emitError("no exact signature; copy signature= from --explain");
  return Found;
}

// fw acts on direct calls in a selected caller, not on the definition of
// the callee. Keep all names and edges explicit. Only module-defined,
// nonrecursive numeric leaves are eligible; never forward an external API.
static constexpr unsigned MaxSites = 64;
static constexpr unsigned MaxLayers = 4;

StringRef forwardRejection(Function &Caller,
                           SmallVectorImpl<CallInst *> &Sites) {
  if (StringRef Reason = rejection(Caller, true); !Reason.empty())
    return Reason;
  for (Instruction &I : instructions(Caller)) {
    auto *Call = dyn_cast<CallInst>(&I);
    if (!Call || isa<IntrinsicInst>(Call))
      continue;
    auto *Target = Call->getCalledFunction();
    if (!Target || Call->isInlineAsm() || Target == &Caller ||
        Target->isDeclaration() || Target->isInterposable() ||
        Target->isIntrinsic())
      return "fw needs a defined direct numeric callee";
    if (Target->isVarArg() ||
        Target->getFunctionType() != Call->getFunctionType() ||
        Target->getCallingConv() != Call->getCallingConv() ||
        (Call->getCallingConv() != CallingConv::C &&
         Call->getCallingConv() != CallingConv::Swift) ||
        Call->hasFnAttr(Attribute::NoDuplicate) ||
        Call->hasFnAttr(Attribute::ReturnsTwice) ||
        Call->hasFnAttr(Attribute::NoReturn) ||
        Call->hasFnAttr(Attribute::AlwaysInline) ||
        Call->hasMetadataOtherThanDebugLoc() ||
        Target->hasFnAttribute(Attribute::AlwaysInline))
      return "fw unsupported call ABI or attributes";
    if (!rejection(*Target).empty() ||
        !llvm::all_of(Target->args(), [](const Argument &A) {
          return scalar(A.getType()) || fixedLanes(A.getType());
        }))
      return "fw requires numeric leaf arguments and body";
    if (Sites.size() >= MaxSites)
      return "fw call-site limit";
    Sites.push_back(Call);
  }
  return Sites.empty() ? "fw needs a direct call" : StringRef();
}

struct ForwardConfig {
  unsigned Times = 1, Probability = 100;
};

// A profile is local to one selected caller. Missing fields inherit only
// from the driver, never from a previous rule or a neighboring annotation.
struct ForwardProfile {
  std::optional<unsigned> Times, Probability;

  bool empty() const { return !Times && !Probability; }

  static bool matches(StringRef S) {
    return S.starts_with("fw_times=") || S.starts_with("fw_prob=");
  }

  bool add(StringRef S) {
    auto [Key, Text] = S.split('=');
    bool Depth = Key == "fw_times";
    auto &Field = Depth ? Times : Probability;
    unsigned Value;
    if ((!Depth && Key != "fw_prob") || Field || Text.empty() ||
        (Text.size() > 1 && Text.front() == '0') ||
        Text.getAsInteger(10, Value) ||
        (Depth ? (Value < 1 || Value > MaxLayers) : Value > 100))
      return false;
    Field = Value;
    return true;
  }

  ForwardConfig resolve(ForwardConfig Defaults) const {
    return {Times.value_or(Defaults.Times),
            Probability.value_or(Defaults.Probability)};
  }
};

bool readForwardConfig(ForwardConfig &Config) {
  ForwardProfile Defaults;
  if (const char *Text = std::getenv("AURORA_FW_TIMES"))
    if (!Defaults.add(std::string("fw_times=") + Text))
      return false;
  if (const char *Text = std::getenv("AURORA_FW_PROB"))
    if (!Defaults.add(std::string("fw_prob=") + Text))
      return false;
  Config = Defaults.resolve({});
  return true;
}

// Never rescan newly generated functions. Each selected edge has its own
// typed chain. The original call keeps its operands, attributes and location.
bool forwardCall(CallInst &Site, unsigned Index, unsigned Times) {
  Function *Leaf = Site.getCalledFunction();
  Function *Next = Leaf;
  auto *M = Site.getModule();
  const auto CC = Site.getCallingConv();
  auto *FT = Site.getFunctionType();
  auto Name = (Site.getFunction()->getName() + ".aurora.fw." + Twine(Index) +
               "." + Leaf->getName())
                  .str();
  for (unsigned Depth = 0; Depth < Times; ++Depth) {
    auto *Forwarder = Function::Create(FT, GlobalValue::InternalLinkage,
                                       Leaf->getAddressSpace(),
                                       Name + "." + std::to_string(Depth), M);
    Forwarder->setCallingConv(CC);
    // Preserve the ABI (including signext/zeroext) without propagating
    // unrelated attributes such as the callee's optimization policy.
    SmallVector<AttributeSet> Params;
    SmallVector<Value *> Args;
    for (auto &A : Forwarder->args()) {
      Params.push_back(Site.getAttributes().getParamAttrs(A.getArgNo()));
      Args.push_back(&A);
    }
    Forwarder->setAttributes(
        AttributeList::get(M->getContext(), AttributeSet(),
                           Site.getAttributes().getRetAttrs(), Params));
    Forwarder->addFnAttr(Attribute::NoInline);
    IRBuilder<> B(BasicBlock::Create(M->getContext(), "entry", Forwarder));
    auto *Inner = B.CreateCall(Next, Args);
    Inner->setCallingConv(CC);
    Inner->setAttributes(Site.getAttributes());
    B.CreateRet(Inner);
    if (verifyFunction(*Forwarder, &errs()))
      return false;
    Next = Forwarder;
  }
  Site.setCalledFunction(Next);
  return true;
}

struct Plan {
  Function *Fn;
  bool SSA = false;
  bool Forward = false;
  ForwardProfile Profile;
  std::optional<unsigned> SplitCount;
  unsigned SubFilter = 0;
  ForwardConfig Config;
  SmallVector<CallInst *, 4> Sites;
  bool Sub = false, Split = false, Fla = false, Wrap = false, Local = false;
};

bool addPlan(Module &M, SmallVectorImpl<Plan> &Work, StringRef Name,
             StringRef Options) {
  auto reject = [&](const Twine &Reason) {
    M.getContext().emitError(Twine("Aurora: ") + Name + ": " + Reason);
    return false;
  };
  auto *Fn = lookupTarget(M, Name);
  if (!Fn)
    return reject("unknown or ambiguous function");
  if (llvm::any_of(Work, [Fn](const Plan &P) { return P.Fn == Fn; }))
    return reject("duplicate function");
  Plan P{Fn};
  SmallVector<StringRef> Steps;
  Options.split(Steps, ',');
  for (auto S : Steps) {
    if (S.consume_front("sub_ops=")) {
      if (!readSubOps(S, P.SubFilter))
        return reject("invalid or duplicate sub_ops");
      continue;
    }
    if (S.consume_front("split_num=")) {
      if (!readSplitCount(S, P.SplitCount))
        return reject("split_num must occur once and be 1..10");
      continue;
    }
    if (ForwardProfile::matches(S)) {
      if (!P.Profile.add(S))
        return reject(Twine("invalid or duplicate fw option: ") + S);
      continue;
    }
    if (S == "ssa") {
      if (P.SSA)
        return reject("duplicate step: ssa");
      P.SSA = true;
      continue;
    }
    bool *Flag = S == "sub"     ? &P.Sub
                 : S == "split" ? &P.Split
                 : S == "fla"   ? &P.Fla
                 : S == "fw"    ? &P.Forward
                 : S == "wrap"  ? &P.Wrap
                                : nullptr;
    if (!Flag || *Flag)
      return reject(Twine("unknown or duplicate step: ") + S);
    *Flag = true;
  }
  if (P.SubFilter && !P.Sub)
    return reject("sub_ops requires sub on the same function");
  if (!P.Split && P.SplitCount)
    return reject("split_num requires split on the same function");
  if (!P.Forward && !P.Profile.empty())
    return reject("local fw options require fw on the same function");
  if (P.Forward && (P.Wrap || P.SSA || P.Fla || P.Split))
    return reject("fw can be combined only with sub");
  if (P.SSA && P.Fla)
    return reject("choose ssa or fla, not both");
  if (P.SSA)
    P.Fla = true;
  Work.push_back(P);
  return true;
}

// Source selection is opt-in. A negative marker wins regardless of declaration
// order. Ignore other tools' attributes; fail on unknown Aurora-prefixed names.
constexpr StringLiteral SourceSteps[] = {"sub", "split", "fla", "wrap", "fw"};
constexpr StringLiteral UnavailableSteps[] = {"bcf", "fco", "indibr", "strenc"};

unsigned stepBit(StringRef Name, ArrayRef<StringLiteral> Steps) {
  for (unsigned I = 0; I < Steps.size(); ++I)
    if (Name == Steps[I])
      return 1u << I;
  return 0;
}

std::string stepList(unsigned Mask, ArrayRef<StringLiteral> Steps, bool Negative = false) {
  std::string Result;
  for (unsigned I = 0; I < Steps.size(); ++I) {
    if (!(Mask & (1u << I)))
      continue;
    if (!Result.empty())
      Result += ',';
    if (Negative)
      Result += "no";
    Result += Steps[I].str();
  }
  return Result;
}

struct SourceFlags {
  // Resolve unavailable directives after all declarations and method
  // annotations have been read. These bits never enter the executable plan.
  unsigned InactiveExclusions = 0, Unsupported = 0, DeclaredVeto = 0;
  unsigned unresolved() const { return Unsupported & ~InactiveExclusions; }
  unsigned cancelled() const { return Unsupported & InactiveExclusions; }
  unsigned Enable = 0, Disable = 0;
  ForwardProfile Profile;
  std::optional<unsigned> SplitCount;
  unsigned SubFilter = 0;
  SmallVector<IntrinsicInst *, 2> Markers;
};
using SourceMap = DenseMap<Function *, SourceFlags>;

bool validatePlan(Module &M, Plan &P, const SourceFlags &Flags) {
  Function *Fn = P.Fn;
  auto reject = [&](const Twine &Reason) {
    M.getContext().emitError(Twine("Aurora: ") + Fn->getName() + ": " + Reason);
    return false;
  };
  // SSA also flattens. Both wrapper forms respect nofw. A veto applies
  // to that step only, not to other operations on the same function.
  unsigned Mask = unsigned(P.Sub) | (unsigned(P.Split) << 1) |
                  (unsigned(P.Fla) << 2) | (unsigned(P.Wrap) << 3) |
                  (unsigned(P.Forward) << 4);
  if (Mask & Flags.Disable)
    return reject("requested step conflicts with a negative annotation");
  if (P.Forward) {
    if (StringRef Error = forwardRejection(*Fn, P.Sites); !Error.empty())
      return reject(Error);
    return true;
  }
  StringRef Why = rejection(*Fn);
  if (!Why.empty()) {
    if (StringRef LocalWhy = localRejection(*Fn, P.Sub); !LocalWhy.empty())
      return reject(Twine(Why) + "; local: " + LocalWhy);
    if ((!P.Sub && !P.Split) || P.Fla || P.Wrap)
      return reject(Twine("unsupported local steps: ") + Why);
    if (P.Split)
      if (StringRef Error = localSplitRejection(*Fn); !Error.empty())
        return reject(Twine("local split: ") + Error);
    P.Local = true;
  }
  if (P.Wrap && !canWrap(*Fn))
    return reject("wrapper ABI unsupported");
  return true;
}

// Explicit selectors prepopulate Flags with exactly the requested functions.
// Do not inspect or consume method markers from any other function.
enum class AnnotationMode { Automatic, Inventory, Selected, Explicit, Query };

bool readAnnotations(Module &M, SourceMap &Flags, AnnotationMode Mode) {
  // Reading a profile and scanning every definition are independent choices.
  // Selected reads settings only for the exact target pre-seeded in Flags.
  const bool Automatic = Mode == AnnotationMode::Automatic ||
                         Mode == AnnotationMode::Inventory;
  const bool Query = Mode == AnnotationMode::Query;
  const bool ReadProfile = Automatic || Mode == AnnotationMode::Selected;
  auto fail = [&](const Twine &Message) {
    M.getContext().emitError(Twine("Aurora annotations: ") + Message);
    return false;
  };
  auto collect = [&](Function *Fn, StringRef Name) -> bool {
    bool Strict = Name.consume_front("aurora:");
    // Only prefixed parameters are ours. Ordinary explicit selection ignores
    // source settings; --from-markers reads them. Both honor all vetoes.
    if (Strict && Name.consume_front("sub_ops=")) {
      if (!ReadProfile)
        return true;
      if (!Fn || Fn->isDeclaration() || !readSubOps(Name, Flags[Fn].SubFilter))
        return fail("invalid or duplicate sub_ops");
      return true;
    }
    if (Strict && Name.consume_front("split_num=")) {
      if (!ReadProfile)
        return true;
      if (!Fn || Fn->isDeclaration() ||
          !readSplitCount(Name, Flags[Fn].SplitCount))
        return fail("split_num must occur once and be 1..10");
      return true;
    }
    if (Strict && ForwardProfile::matches(Name)) {
      if (!ReadProfile)
        return true;
      if (!Fn || Fn->isDeclaration() || !Flags[Fn].Profile.add(Name))
        return fail(Twine("invalid or duplicate fw option: ") + Name);
      return true;
    }
    bool Negative = Name.consume_front("no");
    unsigned Bit = stepBit(Name, SourceSteps);
    if (!Bit) {
      unsigned Missing = stepBit(Name, UnavailableSteps);
      if (Missing && Fn && !Fn->isDeclaration()) {
        auto &State = Flags[Fn];
        (Negative ? State.InactiveExclusions : State.Unsupported) |= Missing;
        return true;
      }
      if (Query || (Missing && Negative))
        return true; // An unavailable step is already disabled.
      if (Strict || Missing)
        return fail(Twine("unsupported flag: ") + Name);
      return true;
    }
    if (!Fn || Fn->isDeclaration())
      return Query || fail("a function definition is required");
    SourceFlags &State = Flags[Fn];
    if (Query && Negative)
      State.DeclaredVeto |= Bit;
    if (Negative && (Bit == 8 || Bit == 16))
      Bit = 8 | 16;
    (Negative ? State.Disable : State.Enable) |= Bit;
    return true;
  };

  if (auto *Global = M.getNamedGlobal("llvm.global.annotations")) {
    if (!Global->hasInitializer())
      return fail("uninitialized annotation table");
    auto *Table = dyn_cast<ConstantArray>(Global->getInitializer());
    if (!Table)
      return fail("invalid annotation table");
    for (auto &Operand : Table->operands()) {
      auto *Record = dyn_cast<ConstantStruct>(Operand.get());
      if (!Record || Record->getNumOperands() < 2)
        return fail("malformed annotation");
      auto *Fn = dyn_cast<Function>(Record->getOperand(0)->stripPointerCasts());
      if (!Fn || (!Automatic && !Query && !Flags.count(Fn)))
        continue; // variables and non-selected functions
      StringRef Name;
      if (!getConstantStringInfo(Record->getOperand(1), Name))
        return fail("expected a constant string");
      if (!collect(Fn, Name))
        return false;
    }
  }

  // Method markers are compiler intrinsics with a reserved prefix, never
  // ordinary functions identified merely by their spelling.
  for (auto &F : M) {
    if (!Automatic && !Query && !Flags.count(&F))
      continue;
    for (auto &I : instructions(F)) {
      auto *II = dyn_cast<IntrinsicInst>(&I);
      if (!II || II->getIntrinsicID() != Intrinsic::annotation)
        continue;
      StringRef Name;
      if (!getConstantStringInfo(II->getArgOperand(1), Name) ||
          !Name.starts_with("aurora:"))
        continue;
      auto *V = dyn_cast<ConstantInt>(II->getArgOperand(0));
      if (!V || !V->isZero() || !II->use_empty() ||
          !II->getType()->isIntegerTy(32)) {
        if (Query)
          continue;
        return fail("marker must be an unused i32 annotation of zero");
      }
      if (!collect(&F, Name))
        return false;
      Flags[&F].Markers.push_back(II);
    }
  }
  // Diagnose only the remaining requests in the selected scope. Do not
  // let a veto on a peer cancel a request on another function.
  if (!Query)
    for (auto &F : M) {
      auto It = Flags.find(&F);
      if (It != Flags.end() && It->second.unresolved())
        return fail(Twine("unsupported flag: ") +
                    stepList(It->second.unresolved(), UnavailableSteps) +
                    " on " + F.getName());
    }
  if (Mode == AnnotationMode::Automatic && Flags.empty())
    return fail("no recognized function markers");
  return true;
}

bool planAnnotations(Module &M, SourceMap &Flags, SmallVectorImpl<Plan> &Work,
                     bool AllowEmpty = false) {
  for (auto &F : M) {
    auto It = Flags.find(&F);
    if (It == Flags.end())
      continue;
    const auto &Profile = It->second.Profile;
    if (!Profile.empty() && !(It->second.Enable & 16)) {
      M.getContext().emitError(Twine("Aurora: ") + F.getName() +
                               ": local fw options require a source fw marker");
      return false;
    }
    if (It->second.SubFilter && !(It->second.Enable & 1)) {
      M.getContext().emitError(Twine("Aurora: ") + F.getName() +
                               ": sub_ops requires a source sub marker");
      return false;
    }
    if (It->second.SplitCount && !(It->second.Enable & 2)) {
      M.getContext().emitError(Twine("Aurora: ") + F.getName() +
                               ": split_num requires a source split marker");
      return false;
    }
    unsigned Active = It->second.Enable & ~It->second.Disable;
    if (!Active)
      continue;
    // Preserve pre-0.12 annotation behavior for leaves. Explicit fw rules
    // or call-site settings never silently turn into entry wrappers.
    if ((Active & 16) && Profile.empty() && !std::getenv("AURORA_FW_TIMES") &&
        !std::getenv("AURORA_FW_PROB") &&
        !llvm::any_of(instructions(F), [](Instruction &I) {
          return isa<CallBase>(I) && !isa<IntrinsicInst>(I);
        }))
      Active = (Active & ~16u) | 8u;
    auto Options = stepList(Active, SourceSteps);
    if (!addPlan(M, Work, F.getName(), Options))
      return false;
    if (Work.back().Sub)
      Work.back().SubFilter = It->second.SubFilter;
    if (Work.back().Split)
      Work.back().SplitCount = It->second.SplitCount;
    if (Work.back().Forward)
      Work.back().Profile = Profile;
  }
  if (AllowEmpty || !Work.empty())
    return true;
  M.getContext().emitError(
      "Aurora annotations: all requested steps were disabled or no active markers");
  return false;
}

bool readPlans(Module &M, SmallVectorImpl<Plan> &Work) {
  auto fail = [&](const Twine &Message) {
    M.getContext().emitError(Twine("Aurora: ") + Message);
    return false;
  };
  const char *Options = std::getenv("AURORA_PASSES");
  const char *Names = std::getenv("AURORA_SYMBOLS");
  if (const char *File = std::getenv("AURORA_RULES_FILE")) {
    if (Options || Names)
      return fail("use either rules or global options, not both");
    auto Buffer = MemoryBuffer::getFile(File);
    if (!Buffer)
      return fail("cannot read rules file");
    StringRef Rest = (*Buffer)->getBuffer();
    unsigned LineNo = 0;
    while (!Rest.empty()) {
      auto [Line, Tail] = Rest.split('\n');
      Rest = Tail;
      ++LineNo;
      Line = Line.trim();
      if (Line.empty() || Line.starts_with("#"))
        continue;
      size_t Cut = Line.find_first_of(" \t");
      if (Cut == StringRef::npos)
        return fail(Twine("invalid rule at line ") + Twine(LineNo));
      auto Steps = Line.take_front(Cut);
      auto Name = Line.drop_front(Cut).trim();
      if (!addPlan(M, Work, Name, Steps))
        return false;
    }
  } else if (Names && *Names) {
    SmallVector<StringRef> Targets;
    StringRef(Names).split(Targets, '\n');
    for (auto Name : Targets)
      if (!addPlan(M, Work, Name, Options ? Options : "sub,split,fla,wrap"))
        return false;
  }
  return !Work.empty() || fail("empty allowlist");
}

// Keep one live source boundary, not an entire translation unit. A
// definition retained only by llvm.global.annotations is not a caller.
unsigned directCallCount(Function &F) {
  unsigned Count = 0;
  for (Use &U : F.uses())
    if (auto *Call = dyn_cast<CallBase>(U.getUser());
        Call && Call->isCallee(&U) && Call->getFunction() != &F)
      ++Count;
  return Count;
}

Function *explicitTarget(Module &M) {
  if (const char *Text = std::getenv("AURORA_SIGNATURE")) {
    if (std::getenv("AURORA_ONLY")) {
      M.getContext().emitError("choose --only or --signature, not both");
      return nullptr;
    }
    return lookupSignature(M, Text);
  }
  if (const char *Name = std::getenv("AURORA_ONLY")) {
    if (auto *F = lookupTarget(M, Name); F && !F->isDeclaration())
      return F;
    M.getContext().emitError("--only requires one exact defined IR symbol");
  }
  return nullptr;
}

bool hasExplicitTarget() {
  return std::getenv("AURORA_SIGNATURE") || std::getenv("AURORA_ONLY");
}

// A guarded selection counts definitions after local vetoes, not annotation
// records. Never break a tie using eligibility or optimization order.
// Inventory permits a successful null selection (an ordinary peer), never
// an invalid profile. The single-file driver still requires one definition.
bool singleMarked(Module &M, SourceMap &Flags, SmallVectorImpl<Plan> &Work,
                  Function *&Chosen, bool Inventory, StringRef Phase) {
  Chosen = nullptr;
  const bool Explicit = hasExplicitTarget();
  const bool FromMarkers = std::getenv("AURORA_FROM_MARKERS") != nullptr;
  const bool Exact = Inventory && Explicit && FromMarkers;
  auto fail = [&](StringRef Why) {
    M.getContext().emitError(Twine(Exact ? "Aurora --library: " : "Aurora --single-marked: ") + Why);
    return false;
  };
  if ((!Exact && (Explicit || FromMarkers)) ||
      std::getenv("AURORA_RULES_FILE") || std::getenv("AURORA_CALLER") ||
      std::getenv("AURORA_SYMBOLS") || std::getenv("AURORA_ANNOTATIONS") ||
      std::getenv("AURORA_PASSES") || std::getenv("AURORA_SUB_OPS") ||
      std::getenv("AURORA_SPLIT_NUM") || std::getenv("AURORA_FW_TIMES") ||
      std::getenv("AURORA_FW_PROB"))
    return fail("cannot combine with other selectors or step overrides");
  if (Exact) {
    // Count a matching definition before looking at its profile. A vetoed,
    // unmarked or disappearing duplicate cannot silently break a tie.
    const char *Raw = std::getenv("AURORA_ONLY");
    if (const char *Sig = std::getenv("AURORA_SIGNATURE")) {
      if (Raw || !*Sig)
        return fail("expected one exact signature or symbol");
      if (!findSignature(M, Sig, Chosen, Phase))
        return false;
    } else {
      if (!Raw || !*Raw)
        return fail("empty symbol");
      Chosen = lookupTarget(M, Raw);
      if (!Chosen && isMethodLabel(Raw) && M.getFunction(Raw))
        return fail("ambiguous method label");
    }
    if (!Chosen || Chosen->isDeclaration()) {
      Chosen = nullptr;
      return true;
    }
    Flags.try_emplace(Chosen);
    if (!readAnnotations(M, Flags, AnnotationMode::Selected))
      return false;
  } else {
    auto Mode = Inventory ? AnnotationMode::Inventory : AnnotationMode::Automatic;
    if (!readAnnotations(M, Flags, Mode))
      return false;
    for (auto &Entry : Flags) {
      const auto &S = Entry.second;
      if (!(S.Enable & ~S.Disable))
        continue;
      if (Chosen)
        return fail("multiple active definitions; use --only or --signature");
      Chosen = Entry.first;
    }
    if (!Chosen && !Inventory)
      return fail("no active definition");
  }
  if (!planAnnotations(M, Flags, Work, Inventory && !Chosen))
    return false;
  if (!Chosen)
    return Work.empty();
  if (Work.size() != 1 || Work.front().Fn != Chosen ||
      Work.front().Forward || Work.front().Wrap)
    return fail("requires one definition without fw or wrap");
  return true;
}

// WeakVH becomes null on deletion instead of following a replacement.
// Keep only scalar settings and the original identity, never marker pointers.
// This guard does not inject attributes or change inlining policy.
enum class SelectionKind { Marked, Inventory, Exact, Batch };

struct SelectionIdentity {
  explicit SelectionIdentity(SelectionKind Kind) : Kind(Kind) {}
  const SelectionKind Kind;
  bool Failed = true;
  bool Peer = false;
  WeakVH Original;
  ForwardProfile Profile;
  std::string Name;
  unsigned Enable = 0, Disable = 0, SubFilter = 0;
  std::optional<unsigned> SplitCount;

  // Rules and automatic selection can name multiple definitions. Snapshot
  // exclusions only; this scan must not consume markers or select functions.
  struct Veto {
    WeakVH Original;
    std::string Name;
    unsigned Disable;
  };
  SmallVector<Veto, 4> Vetoes;

  bool checkVetoes(Module &M, ArrayRef<Plan> Work, const SourceMap &Flags) const {
    DenseMap<Function *, unsigned> Required;
    for (const auto &V : Vetoes) {
      if (auto *F = dyn_cast_or_null<Function>(static_cast<Value *>(V.Original)))
        Required[F] |= V.Disable;
      if (auto *F = M.getFunction(V.Name))
        Required[F] |= V.Disable;
    }
    for (const Plan &P : Work)
      if (Required.lookup(P.Fn) & ~Flags.find(P.Fn)->second.Disable) {
        M.getContext().emitError(Twine("Aurora: negative annotation changed during optimization: ") +
                                 P.Fn->getName());
        return false;
      }
    return true;
  }

  bool matches(Function *F, const SourceFlags &S) const {
    return Original == F && Name == F->getName() && Enable == S.Enable &&
           Disable == S.Disable && SubFilter == S.SubFilter && SplitCount == S.SplitCount &&
           Profile.Times == S.Profile.Times && Profile.Probability == S.Profile.Probability;
  }
};

static constexpr StringLiteral BoundaryKey("aurora.pending-boundary");

struct CheckSelectionPass : PassInfoMixin<CheckSelectionPass> {
  explicit CheckSelectionPass(std::shared_ptr<SelectionIdentity> State) : State(State) {}
  std::shared_ptr<SelectionIdentity> State;

  PreservedAnalyses run(Module &M, ModuleAnalysisManager &) {
    auto reject = [&](StringRef Why) {
      if (State)
        State->Failed = true;
      M.getContext().emitError(Twine("Aurora --keep-boundary: ") + Why);
      return PreservedAnalyses::all();
    };
    const bool Batch = State->Kind == SelectionKind::Batch;
    if (Batch) {
      State->Failed = true;
      State->Vetoes.clear();
      SourceMap Snapshot;
      if (!readAnnotations(M, Snapshot, AnnotationMode::Query))
        return PreservedAnalyses::all();
      for (const auto &E : Snapshot)
        if (E.second.Disable)
          State->Vetoes.push_back({E.first, E.first->getName().str(), E.second.Disable});
      State->Failed = false;
      if (!std::getenv("AURORA_KEEP_BOUNDARY"))
        return PreservedAnalyses::all();
    }
    if (std::getenv("AURORA_RULES_FILE") || std::getenv("AURORA_CALLER") ||
        std::getenv("AURORA_SYMBOLS"))
      return reject("expected one target or one active annotation");
    Function *Chosen = nullptr;
    if (!Batch) {
      State->Failed = true;
      SourceMap Flags;
      if (State->Kind == SelectionKind::Exact) {
        // Inlining must not resolve an ambiguous signature. Likewise, a
        // deleted block must not silently revoke a source-level exclusion.
        Chosen = explicitTarget(M);
        if (!Chosen)
          return PreservedAnalyses::all();
        Flags.try_emplace(Chosen);
        auto Mode = std::getenv("AURORA_FROM_MARKERS") ? AnnotationMode::Selected
                                                       : AnnotationMode::Explicit;
        if (!readAnnotations(M, Flags, Mode))
          return PreservedAnalyses::all();
      } else {
        SmallVector<Plan> Work;
        if (!singleMarked(M, Flags, Work, Chosen,
                          State->Kind == SelectionKind::Inventory, "early"))
          return PreservedAnalyses::all();
        State->Peer = !Chosen;
        if (State->Peer) {
          State->Failed = false;
          return PreservedAnalyses::all();
        }
      }
      const auto &S = Flags[Chosen];
      State->Original = Chosen;
      State->Name = Chosen->getName().str();
      State->Enable = S.Enable;
      State->Disable = S.Disable;
      State->SubFilter = S.SubFilter;
      State->SplitCount = S.SplitCount;
      State->Profile = S.Profile;
      State->Failed = false;
      if (!std::getenv("AURORA_KEEP_BOUNDARY"))
        return PreservedAnalyses::all();
    } else {
      SourceMap Flags;
      if (!readAnnotations(M, Flags, AnnotationMode::Automatic))
        return PreservedAnalyses::all();
      for (auto &Entry : Flags) {
        auto &S = Entry.second;
        if (!(S.Enable & ~S.Disable))
          continue;
        if (Chosen)
          return reject("multiple active annotations; use --only or --signature");
        Chosen = Entry.first;
      }
      if (!Chosen)
        return reject("no active annotation");
    }
    if (Chosen->hasFnAttribute(Attribute::AlwaysInline))
      return reject("cannot override always_inline");
    if (!directCallCount(*Chosen))
      return reject("no direct caller before optimization");
    if (llvm::any_of(M, [](Function &F) { return F.hasFnAttribute(BoundaryKey); }))
      return reject("reserved boundary attribute already present");
    Chosen->removeFnAttr(Attribute::InlineHint);
    Chosen->addFnAttr(Attribute::NoInline);
    Chosen->addFnAttr(BoundaryKey, Chosen->getName());
    return PreservedAnalyses::none();
  }
};

// Before publishing, verify that the same definition survived, was not
// cloned, and still has a real call edge. Never force an unused definition
// into the object. Remove the temporary compiler-only identity marker.
bool confirmBoundary(Module &M, Function *Target) {
  auto reject = [&](StringRef Why) {
    M.getContext().emitError(Twine("Aurora --keep-boundary: ") + Why);
    return false;
  };
  if (!Target || !Target->hasFnAttribute(BoundaryKey) ||
      Target->getFnAttribute(BoundaryKey).getValueAsString() != Target->getName() ||
      !Target->hasFnAttribute(Attribute::NoInline))
    return reject("target boundary did not survive optimization");
  for (auto &F : M)
    if (&F != Target && F.hasFnAttribute(BoundaryKey))
      return reject("multiple optimized copies of the selected definition");
  auto N = directCallCount(*Target);
  if (!N)
    return reject("no direct caller after optimization");
  Target->removeFnAttr(BoundaryKey);
  errs() << "Aurora boundary ";
  errs().write_escaped(Target->getName());
  errs() << " directCalls=" << N << "\n";
  return true;
}

void explainSource(const SourceFlags &Flags) {
  const unsigned Active = Flags.Enable & ~Flags.Disable;
  outs() << "\tsourceSteps=" << (Active ? stepList(Active, SourceSteps) : "none");
  if (Flags.DeclaredVeto)
    outs() << "\texcluded=" << stepList(Flags.DeclaredVeto, SourceSteps, true);
  if (Flags.InactiveExclusions)
    outs() << "\tinactiveExclusions="
           << stepList(Flags.InactiveExclusions, UnavailableSteps, true);
  if (Flags.cancelled())
    outs() << "\tcancelled=" << stepList(Flags.cancelled(), UnavailableSteps);
  if (Flags.unresolved())
    outs() << "\tunsupported=" << stepList(Flags.unresolved(), UnavailableSteps);
}

StringRef queryName(Function &F) {
  StringRef Name = F.getName();
  if (Name.starts_with("\1") && isMethodLabel(Name.drop_front()) &&
      lookupTarget(*F.getParent(), Name.drop_front()) == &F)
    return Name.drop_front();
  return Name;
}

// This inventory must see even directives in branches optimized away later.
// Read, but never consume, the marker intrinsics in the caller's module.
struct BeforeInlinePass : PassInfoMixin<BeforeInlinePass> {
  PreservedAnalyses run(Module &M, ModuleAnalysisManager &) {
    SourceMap Profiles;
    if (!readAnnotations(M, Profiles, AnnotationMode::Query))
      return PreservedAnalyses::all();
    for (auto &F : M) {
      if (F.isDeclaration())
        continue;
      outs() << queryName(F) << "\tdirectCalls=" << directCallCount(F)
             << "\talwaysInline=" << (F.hasFnAttribute(Attribute::AlwaysInline) ? "yes" : "no");
      if (auto It = Profiles.find(&F); It != Profiles.end())
        explainSource(It->second);
      if (auto Text = displaySignature(F.getName()); !Text.empty())
        outs() << "\tsignature=" << Text;
      outs() << "\n";
    }
    return PreservedAnalyses::all();
  }
};

struct AuroraPass : PassInfoMixin<AuroraPass> {
  explicit AuroraPass(bool Clang = false, std::shared_ptr<SelectionIdentity> State = {})
      : FromClang(Clang), State(State) {}
  std::shared_ptr<SelectionIdentity> State;
  bool FromClang;
  PreservedAnalyses run(Module &M, ModuleAnalysisManager &MA) {
    if (const char *Mode = std::getenv("AURORA_QUERY")) {
      if (StringRef(Mode) == "before-inline")
        return BeforeInlinePass().run(M, MA);
      bool Explain = StringRef(Mode) == "explain";
      // The compiler consumes selected method markers before classifying
      // numeric operations. Model this only on a copy for --explain; the
      // caller's IR and every ordinary call must remain intact.
      std::unique_ptr<Module> Copy;
      if (Explain && llvm::any_of(M, [](Function &F) {
            return F.getIntrinsicID() == Intrinsic::annotation;
          }))
        Copy = CloneModule(M);
      Module &Scan = Copy ? *Copy : M;
      SourceMap Profiles;
      if (Explain && !readAnnotations(Scan, Profiles, AnnotationMode::Query))
        return PreservedAnalyses::all();
      if (Copy)
        for (auto &Entry : Profiles)
          for (auto *II : Entry.second.Markers)
            II->eraseFromParent();
      for (auto &F : Scan) {
        if (F.isDeclaration())
          continue;
        SmallVector<CallInst *, 4> Sites;
        StringRef Why = rejection(F);
        bool CanSplit = !Why.empty() && localSplitRejection(F).empty();
        auto It = Profiles.find(&F);
        unsigned Veto = It == Profiles.end() ? 0 : It->second.Disable;
        StringRef Name = Explain ? queryName(F) : F.getName();
        if (Why.empty())
          outs() << Name << "\tblocks=" << F.size()
                 << "\twrap=" << (canWrap(F) && !(Veto & 8) ? "yes" : "no");
        else if (Explain && forwardRejection(F, Sites).empty()) {
          bool Sub = !(Veto & 1) && localRejection(F).empty();
          bool FW = !(Veto & 16);
          outs() << Name << "\tblocks=" << F.size()
                 << "\twrap=no\tpasses="
                 << (FW ? (Sub ? "sub,fw" : "fw") : (Sub ? "sub" : "none"))
                 << "\tfwSites=" << (FW ? Sites.size() : 0);
        } else if (StringRef LocalWhy = localRejection(F); LocalWhy.empty() || CanSplit) {
          bool Sub = !(Veto & 1) && LocalWhy.empty();
          bool Split = !(Veto & 2) && CanSplit;
          outs() << Name << "\tblocks=" << F.size()
                 << "\twrap=no\tpasses="
                 << (Split ? (Sub ? "sub,split" : "split") : (Sub ? "sub" : "none"))
                 << "\tscope=local\tlimit=" << Why;
        } else if (Explain)
          outs() << Name << "\trejected=" << Why
                 << "\tlocal-rejected=" << LocalWhy;
        else
          continue;
        if (Explain && (Why.empty() || CanSplit || localRejection(F).empty())) {
          outs() << "\tsubOps=" << describeSubOps((Veto & 1) ? 0 : eligibleSubOps(F));
          if (auto N = integerBuiltins(F).size())
            outs() << "\tintBuiltins=" << N;
        }
        if (Explain && It != Profiles.end())
          explainSource(It->second);
        if (Veto & 16)
          outs() << "\tveto=nofw";
        if (Explain)
          if (auto Text = displaySignature(F.getName()); !Text.empty())
            outs() << "\tsignature=" << Text;
        outs() << "\n";
      }
      return PreservedAnalyses::all();
    }
    unsigned Seed = 1;
    if (auto *S = std::getenv("AURORA_SEED");
        S && StringRef(S).getAsInteger(10, Seed)) {
      M.getContext().emitError("invalid seed: use UInt32");
      return PreservedAnalyses::all();
    }
    SmallVector<Plan> Work;
    SourceMap Flags;
    const char *Single = std::getenv("AURORA_SINGLE_MARKED");
    if (State && State->Failed)
      return PreservedAnalyses::all(); // Already diagnosed at pipeline start.
    bool Inventory = Single && FromClang && StringRef(Single) == "inventory";
    Function *Only = nullptr;
    if (Single) {
      if (!singleMarked(M, Flags, Work, Only, Inventory, "optimized"))
        return PreservedAnalyses::all();
      if (Inventory && !Only) {
        if (State && State->Peer)
          errs() << "Aurora inventory peer\n";
        else
          M.getContext().emitError("Aurora: selected definition lost during optimization");
        return PreservedAnalyses::all();
      }
    } else {
      Only = explicitTarget(M);
      if (hasExplicitTarget() && !Only)
        return PreservedAnalyses::all();
    }
    const char *Boundary = FromClang ? std::getenv("AURORA_KEEP_BOUNDARY") : nullptr;
    const bool CheckedExact = FromClang && !Single && Only;
    const bool CheckedSignature = CheckedExact && std::getenv("AURORA_SIGNATURE");
    const bool FromMarkers = Single || std::getenv("AURORA_FROM_MARKERS") != nullptr;
    if (CheckedExact) {
      if (!State || State->Kind != SelectionKind::Exact ||
          State->Original != Only || State->Name != Only->getName()) {
        M.getContext().emitError("Aurora: selected definition changed during optimization");
        return PreservedAnalyses::all();
      }
      // Re-read only this definition. Explicit options ignore positive source
      // settings, but exclusions must survive. Marker selection also pins the
      // full profile. Do not keep pointers to pre-optimization intrinsics.
      Flags.try_emplace(Only);
      if (!readAnnotations(M, Flags, FromMarkers ? AnnotationMode::Selected
                                                : AnnotationMode::Explicit))
        return PreservedAnalyses::all();
      if (State->Disable != Flags[Only].Disable) {
        M.getContext().emitError("Aurora: negative annotation changed during optimization");
        return PreservedAnalyses::all();
      }
      if (FromMarkers && !State->matches(Only, Flags[Only])) {
        M.getContext().emitError("Aurora: source profile changed during optimization");
        return PreservedAnalyses::all();
      }
      // Return the same verified, unmodified IR for both audit clients.
      if (std::getenv("AURORA_EXACT_BASELINE") ||
          (CheckedSignature && std::getenv("AURORA_SIGNATURE_BASELINE"))) {
        if (Boundary && !confirmBoundary(M, Only))
          return PreservedAnalyses::none();
        errs() << (CheckedSignature ? "Aurora signature " : "Aurora exact ")
               << "target-hex=" << toHex(Only->getName()) << "\n";
        return Boundary ? PreservedAnalyses::none() : PreservedAnalyses::all();
      }
    }
    if (Single && FromClang) {
      if (!State || !State->matches(Only, Flags[Only])) {
        M.getContext().emitError(Inventory ? "Aurora --library: definition or profile changed during optimization"
                                           : "Aurora --single-marked: definition or profile changed during optimization");
        return PreservedAnalyses::all();
      }
      if (Inventory || StringRef(Single) == "baseline") {
        // Return untouched optimized IR to the audit. opt will independently
        // recheck cardinality before applying the single selected profile.
        if (Boundary && !confirmBoundary(M, Only))
          return PreservedAnalyses::none();
        errs() << (Inventory ? "Aurora inventory " : "Aurora single-marked ")
               << "target-hex=" << toHex(Only->getName()) << "\n";
        return Boundary ? PreservedAnalyses::none() : PreservedAnalyses::all();
      }
    }
    if (Boundary && StringRef(Boundary) == "baseline") {
      // Static audit feeds this common optimized IR to both builds.
      confirmBoundary(M, Only);
      return PreservedAnalyses::none();
    }
    bool Rules = std::getenv("AURORA_RULES_FILE");
    const char *Caller = std::getenv("AURORA_CALLER");
    if (Caller &&
        (Only || Rules || std::getenv("AURORA_SYMBOLS") ||
         std::getenv("AURORA_ANNOTATIONS") || std::getenv("AURORA_PASSES"))) {
      M.getContext().emitError("--caller requires exclusive selection");
      return PreservedAnalyses::all();
    }
    if (FromMarkers && (!Only || std::getenv("AURORA_PASSES") ||
                        std::getenv("AURORA_SUB_OPS") || std::getenv("AURORA_SPLIT_NUM") ||
                        std::getenv("AURORA_FW_TIMES") || std::getenv("AURORA_FW_PROB"))) {
      M.getContext().emitError(
          "--from-markers requires one exact target without step overrides");
      return PreservedAnalyses::all();
    }
    bool Automatic =
        !Caller && !Only &&
        ((FromClang && !Rules) || std::getenv("AURORA_ANNOTATIONS"));
    if (((Automatic || Only) && (Rules || std::getenv("AURORA_SYMBOLS"))) ||
        (Automatic && std::getenv("AURORA_PASSES")) ||
        (Only && std::getenv("AURORA_ANNOTATIONS"))) {
      M.getContext().emitError(
          "Aurora: cannot combine source markers with other selectors");
      return PreservedAnalyses::all();
    }
    if (Only)
      Flags.try_emplace(Only);
    else if (!Automatic) {
      if (!(Caller ? addPlan(M, Work, Caller, "fw") : readPlans(M, Work)))
        return PreservedAnalyses::all();
      for (const Plan &P : Work)
        Flags.try_emplace(P.Fn);
    }
    auto Mode = FromMarkers ? AnnotationMode::Selected
                : Automatic ? AnnotationMode::Automatic
                            : AnnotationMode::Explicit;
    if (!Single && !CheckedExact && !readAnnotations(M, Flags, Mode))
      return PreservedAnalyses::all();
    if (!Single && (Automatic || FromMarkers) && !planAnnotations(M, Flags, Work))
      return PreservedAnalyses::all();
    if (FromMarkers && (Work.size() != 1 || Work.front().Fn != Only ||
                        Work.front().Wrap || Work.front().Forward)) {
      M.getContext().emitError(
          "--from-markers requires one marked definition without fw or wrap");
      return PreservedAnalyses::all();
    }

    if (State && State->Kind == SelectionKind::Batch &&
        !State->checkVetoes(M, Work, Flags))
      return PreservedAnalyses::all();

    // A disabled method or a non-target must retain its complete body.
    // Remove marker intrinsics only from selected definitions and before
    // classifying their instruction shape. No transform runs until the
    // entire selection has passed validation.
    auto consume = [&](Function *F) {
      for (auto *II : Flags[F].Markers)
        II->eraseFromParent();
    };
    if (Only && !FromMarkers) {
      consume(Only);
      const char *Explicit = std::getenv("AURORA_PASSES");
      // Preserve successful --only builds. Use split alone for numeric
      // buffers lacking any legal integer replacement (e.g. signed add).
      const char *Default = rejection(*Only).empty() ? "sub,split,ssa" : "sub";
      if (!Explicit && !eligibleSubOps(*Only) && localSplitRejection(*Only).empty())
        Default = "split";
      if (!addPlan(M, Work, Only->getName(), Explicit ? Explicit : Default))
        return PreservedAnalyses::none();
      if (Work.front().Wrap || Work.front().Forward) {
        M.getContext().emitError("--only does not create wrappers");
        return PreservedAnalyses::none();
      }
    } else {
      for (const Plan &P : Work)
        consume(P.Fn);
    }
    if (Boundary && !confirmBoundary(M, Work.size() == 1 ? Work.front().Fn : nullptr))
      return PreservedAnalyses::none();
    for (Plan &P : Work)
      if (!validatePlan(M, P, Flags[P.Fn]))
        return PreservedAnalyses::none();
    unsigned DefaultOps = 0;
    if (const char *Text = std::getenv("AURORA_SUB_OPS")) {
      if (!readSubOps(Text, DefaultOps) ||
          !llvm::any_of(Work, [](const Plan &P) { return P.Sub; })) {
        M.getContext().emitError(
            "sub_ops needs a sub target and distinct integer opcodes");
        return PreservedAnalyses::none();
      }
    }
    for (Plan &P : Work) {
      if (!P.Sub)
        continue;
      if (!P.SubFilter)
        P.SubFilter = DefaultOps;
      if (P.SubFilter && !(P.SubFilter & eligibleSubOps(*P.Fn))) {
        M.getContext().emitError(Twine("Aurora: ") + P.Fn->getName() +
                                 ": no eligible operation matches sub_ops");
        return PreservedAnalyses::none();
      }
    }
    if (const char *Text = std::getenv("AURORA_SPLIT_NUM")) {
      std::optional<unsigned> Default;
      if (!readSplitCount(Text, Default) ||
          !llvm::any_of(Work, [](const Plan &P) { return P.Split; })) {
        M.getContext().emitError("split_num requires a split target and 1..10");
        return PreservedAnalyses::none();
      }
      for (Plan &P : Work)
        if (P.Split && !P.SplitCount)
          P.SplitCount = Default;
    }
    ForwardConfig Defaults;
    if (!readForwardConfig(Defaults)) {
      M.getContext().emitError("fw_times must be 1..4; fw_prob must be 0..100");
      return PreservedAnalyses::none();
    }
    bool HasForward =
        llvm::any_of(Work, [](const Plan &P) { return P.Forward; });
    if (!HasForward &&
        (std::getenv("AURORA_FW_TIMES") || std::getenv("AURORA_FW_PROB"))) {
      M.getContext().emitError("fw options require a selected fw caller");
      return PreservedAnalyses::none();
    }
    // Determine all sampled edges before publishing any changes. Keep the
    // sequence stable across runs, independent of pointer values.
    unsigned Total = 0;
    for (Plan &P : Work) {
      if (!P.Forward)
        continue;
      P.Config = P.Profile.resolve(Defaults);
      SmallVector<uint32_t> Key{Seed};
      for (unsigned char Byte : P.Fn->getName().bytes())
        Key.push_back(Byte);
      std::seed_seq Init(Key.begin(), Key.end());
      std::mt19937 Rng(Init);
      std::uniform_int_distribution<unsigned> Percent(0, 99);
      for (auto *&Site : P.Sites) {
        if (Percent(Rng) >= P.Config.Probability)
          Site = nullptr;
        else
          Total += P.Config.Times;
      }
      if (!P.Sub &&
          !llvm::any_of(P.Sites, [](CallInst *C) { return C != nullptr; })) {
        M.getContext().emitError("fw selected no call sites; no output");
        return PreservedAnalyses::none();
      }
      if (Total > MaxSites * MaxLayers) {
        M.getContext().emitError("fw module helper limit exceeded");
        return PreservedAnalyses::none();
      }
    }
    auto &Log = FromClang ? errs() : outs();
    auto &AM = MA.getResult<FunctionAnalysisManagerModuleProxy>(M).getManager();
    for (auto &P : Work) {
      Function *F = P.Fn;
      auto Before = F->size();
      auto Builtins = integerBuiltins(*F);
      Shape BeforeShape;
      if (P.Local)
        BeforeShape = protectedShape(*F);
      unsigned VectorSub = 0;
      unsigned Sub = P.Sub ? substitute(*F, VectorSub, P.SubFilter) : 0;
      unsigned Forwarded = 0;
      for (unsigned I = 0; I < P.Sites.size(); ++I) {
        if (auto *C = P.Sites[I]) {
          if (!forwardCall(*C, I, P.Config.Times)) {
            M.getContext().emitError("invalid fw helper");
            return PreservedAnalyses::none();
          }
          ++Forwarded;
        }
      }
      // Validate the arithmetic phase before introducing any new edges.
      if (P.Local && (BeforeShape != protectedShape(*F) || (P.Sub && !Sub))) {
        M.getContext().emitError("local structure check failed: " + F->getName());
        return PreservedAnalyses::none();
      }
      unsigned Split = 0;
      if (P.Split) {
        Shape Original;
        SmallVector<BasicBlock *> Parts;
        if (P.Local)
          Original = partitionShape(*F);
        auto Added = splitBlocks(*F, P.SplitCount.value_or(1),
                                 P.Local ? &Parts : nullptr);
        if (!Added) {
          M.getContext().emitError(Twine("Aurora: ") + F->getName() +
                                   ": split would exceed 256 new blocks");
          return PreservedAnalyses::none();
        }
        Split = *Added;
        if (P.Local && (!Split || Parts.size() != Split ||
                        Original != partitionShape(*F, Parts))) {
          M.getContext().emitError("local partition check failed: " + F->getName());
          return PreservedAnalyses::none();
        }
      }
      unsigned Cases = P.Fla ? flatten(*F, AM, Seed) : 0;
      unsigned Promoted = P.SSA ? restoreSSA(*F) : 0;
      if (P.SSA && llvm::any_of(instructions(*F), [](Instruction &I) {
            return isa<AllocaInst>(I);
          })) {
        M.getContext().emitError(
            "unexpected stack slots after SSA reconstruction");
        return PreservedAnalyses::none();
      }
      AM.invalidate(*F, PreservedAnalyses::none());
      auto After = F->size();
      if (Builtins != integerBuiltins(*F)) {
        M.getContext().emitError("integer builtin identity or zero policy changed: " +
                                 F->getName());
        return PreservedAnalyses::none();
      }
      if (P.Wrap)
        wrap(*F);
      if (verifyFunction(*F, &errs())) {
        M.getContext().emitError("invalid function after processing: " + F->getName());
        return PreservedAnalyses::none();
      }
      if (!(Sub || Split || Cases || P.Wrap || Forwarded)) {
        M.getContext().emitError("unchanged function: " + F->getName());
        return PreservedAnalyses::none();
      }
      Log << "Aurora ";
      Log.write_escaped(F->getName());
      Log << " sub=" << Sub << " split=" << Split << " cases=" << Cases
          << " blocks=" << Before << "->" << After
          << " wrap=" << unsigned(P.Wrap) << " seed=" << Seed;
      if (FromClang)
        Log << " vetoChecked=1";
      if (!Builtins.empty())
        Log << " intBuiltins=" << Builtins.size();
      if (P.SubFilter)
        Log << " subOps=" << describeSubOps(P.SubFilter);
      if (P.SplitCount)
        Log << " splitNum=" << *P.SplitCount;
      if (P.Forward)
        Log << " fwSites=" << Forwarded << "/" << P.Sites.size()
            << " fwTimes=" << P.Config.Times << " fwProb=" << P.Config.Probability;
      Log << (VectorSub ? " vectorSub=" + std::to_string(VectorSub) : "")
          << (P.Local ? " scope=local shape=ok" : "")
          << (P.Local && P.Split ? " partition=ok" : "")
          << (P.SSA ? " ssa=1 promoted=" + std::to_string(Promoted) : "")
          << (CheckedSignature ? " signatureChecked=1" : "")
          << (Single ? " selection=single-marked" : "")
          << (FromMarkers ? " profile=markers" : "")
          << (Only        ? " source=only"
              : Caller    ? " source=caller"
              : Automatic ? " source=annotation"
              : Rules     ? " source=rules"
                          : "")
          << "\n";
    }
    if (FromClang && verifyModule(M, &errs()))
      M.getContext().emitError("Aurora: invalid module after annotated build");
    return PreservedAnalyses::none();
  }
};
} // namespace
extern "C" LLVM_ATTRIBUTE_WEAK PassPluginLibraryInfo llvmGetPassPluginInfo() {
  return {LLVM_PLUGIN_API_VERSION, "Aurora", "0.36.0", [](PassBuilder &P) {
            // Do not change an ordinary compilation just because the plugin
            // was loaded. The driver opts in only for this compiler process.
            if (const auto *A = std::getenv("AURORA_CLANG_ANNOTATIONS");
                A && StringRef(A) == "1") {
              std::shared_ptr<SelectionIdentity> State;
              if (const char *Mode = std::getenv("AURORA_SINGLE_MARKED"))
                State = std::make_shared<SelectionIdentity>(
                    StringRef(Mode) == "inventory" ? SelectionKind::Inventory
                                                  : SelectionKind::Marked);
              else if (hasExplicitTarget())
                State = std::make_shared<SelectionIdentity>(SelectionKind::Exact);
              else
                State = std::make_shared<SelectionIdentity>(SelectionKind::Batch);
              P.registerPipelineStartEPCallback(
                  [State](ModulePassManager &PM, OptimizationLevel) {
                    PM.addPass(CheckSelectionPass(State));
                  });
              P.registerOptimizerLastEPCallback([State](ModulePassManager &PM,
                                                   OptimizationLevel,
                                                   ThinOrFullLTOPhase Phase) {
                if (Phase == ThinOrFullLTOPhase::None)
                  PM.addPass(AuroraPass(true, State));
              });
            }
            P.registerPipelineParsingCallback(
                [](StringRef Name, ModulePassManager &PM,
                   ArrayRef<PassBuilder::PipelineElement>) {
                  if (Name == "aurora-before-inline") {
                    PM.addPass(BeforeInlinePass());
                    return true;
                  }
                  if (Name != "aurora")
                    return false;
                  PM.addPass(AuroraPass());
                  return true;
                });
          }};
}
