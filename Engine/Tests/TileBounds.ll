declare i16 @llvm.cttz.i16(i16, i1 immarg)
declare <4 x i32> @llvm.ctlz.v4i32(<4 x i32>, i1 immarg)
declare <4 x i32> @llvm.ctpop.v4i32(<4 x i32>)
declare i32 @llvm.vector.reduce.add.v4i32(<4 x i32>)
declare i32 @llvm.vector.reduce.add.v8i32(<8 x i32>)
declare i1 @llvm.vector.reduce.and.v4i1(<4 x i1>)
declare i24 @llvm.ctpop.i24(i24)
declare float @llvm.vector.reduce.fadd.v4f32(float, <4 x float>)
declare i128 @llvm.bitreverse.i128(i128)

define i16 @narrow(i16 %x) {
  %n = call i16 @llvm.cttz.i16(i16 %x, i1 true)
  %r = xor i16 %n, 3
  ret i16 %r
}

define i32 @vector(<4 x i32> %x) {
  %n = call <4 x i32> @llvm.ctlz.v4i32(<4 x i32> %x, i1 false)
  %v = xor <4 x i32> %x, %n
  %p = call <4 x i32> @llvm.ctpop.v4i32(<4 x i32> %v)
  %sum = call i32 @llvm.vector.reduce.add.v4i32(<4 x i32> %p)
  ret i32 %sum
}

define i32 @wide(<8 x i32> %x) {
  %n = call i32 @llvm.vector.reduce.add.v8i32(<8 x i32> %x)
  %r = xor i32 %n, 3
  ret i32 %r
}

define i32 @mask(<4 x i1> %x, i32 %y) {
  %n = call i1 @llvm.vector.reduce.and.v4i1(<4 x i1> %x)
  %t = zext i1 %n to i32
  %r = add i32 %t, %y
  ret i32 %r
}

define i24 @odd(i24 %x) {
  %n = call i24 @llvm.ctpop.i24(i24 %x)
  %r = xor i24 %n, 3
  ret i24 %r
}

define i32 @mixed(ptr %p) {
  %x = load i128, ptr %p
  %n = call i128 @llvm.bitreverse.i128(i128 %x)
  %t = trunc i128 %n to i32
  %r = xor i32 %t, 3
  ret i32 %r
}

define i32 @floating(<4 x float> %x) {
  %n = call float @llvm.vector.reduce.fadd.v4f32(float 0.0, <4 x float> %x)
  %t = bitcast float %n to i32
  %r = xor i32 %t, 3
  ret i32 %r
}

define i32 @intrinsic_only(<4 x i32> %x) {
  %n = call i32 @llvm.vector.reduce.add.v4i32(<4 x i32> %x)
  ret i32 %n
}
