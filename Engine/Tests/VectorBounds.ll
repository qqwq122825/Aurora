; Every negative case contains an instruction that must not be rewritten.
define <4 x i32> @flags(<4 x i32> %a, <4 x i32> %b) {
  %x = add nsw <4 x i32> %a, %b
  %y = sub nuw <4 x i32> %x, %b
  %z = or disjoint <4 x i32> %y, %a
  %v = xor <4 x i32> %z, %b
  ret <4 x i32> %v
}

define <4 x i1> @mask(<4 x i1> %a, <4 x i1> %b) {
  %z = xor <4 x i1> %a, %b
  ret <4 x i1> %z
}

define <4 x float> @floats(<4 x float> %a, <4 x float> %b) {
  %z = fadd <4 x float> %a, %b
  ret <4 x float> %z
}

define <8 x i32> @wide(<8 x i32> %a, <8 x i32> %b) {
  %z = add <8 x i32> %a, %b
  ret <8 x i32> %z
}

define i32 @mixedWide(ptr %p, <8 x i32> %v, i32 %a) {
  store <8 x i32> %v, ptr %p
  %z = xor i32 %a, 17
  ret i32 %z
}

define i32 @scalable(i32 %a, <vscale x 4 x i32> %v) {
  %z = extractelement <vscale x 4 x i32> %v, i32 0
  %w = add i32 %z, %a
  ret i32 %w
}

define <4 x i24> @odd(<4 x i24> %a, <4 x i24> %b) {
  %z = and <4 x i24> %a, %b
  ret <4 x i24> %z
}

define i32 @pointers(ptr %p, <2 x ptr> %v, i32 %a) {
  store <2 x ptr> %v, ptr %p
  %z = xor i32 %a, 17
  ret i32 %z
}

define <4 x i32> @volatileLoad(ptr %p, <4 x i32> %a) {
  %v = load volatile <4 x i32>, ptr %p
  %z = add <4 x i32> %a, %v
  ret <4 x i32> %z
}

define <2 x i64> @pair(<2 x i64> %a, <2 x i64> %b) {
  %z = sub <2 x i64> %a, %b
  ret <2 x i64> %z
}
