define i32 @mixed(i32 %a, i32 %b) {
  %s = mul nsw i32 %a, %b
  %u = mul nuw i32 %s, %b
  %v = mul i32 %u, %b
  %r = xor i32 %v, %a
  ret i32 %r
}

define <4 x i32> @mixedVector(<4 x i32> %a, <4 x i32> %b) {
  %s = mul nsw <4 x i32> %a, %b
  %u = mul nuw <4 x i32> %s, %b
  %v = mul <4 x i32> %u, %b
  ret <4 x i32> %v
}

define i32 @checked(i32 %a, i32 %b) {
  %s = mul nuw nsw i32 %a, %b
  ret i32 %s
}

define double @real(double %a, double %b) {
  %v = fmul double %a, %b
  ret double %v
}

define i128 @wide(i128 %a, i128 %b) {
  %v = mul i128 %a, %b
  ret i128 %v
}

define zeroext i8 @narrow(i8 zeroext %a, i8 zeroext %b) {
  %v = mul i8 %a, %b
  ret i8 %v
}
