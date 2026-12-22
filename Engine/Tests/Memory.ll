; A plain update plus disallowed cases. All have meaningful integer ops.
define void @bump(ptr %p, i32 %step) {
  %a = load i32, ptr %p
  %b = add i32 %a, %step
  store i32 %b, ptr %p
  ret void
}
define i32 @ordered(ptr %p) {
  %v = load atomic i32, ptr %p acquire, align 4
  %r = add i32 %v, 3
  ret i32 %r
}
define i32 @special(ptr %p) {
  %v = load volatile i32, ptr %p
  %r = add i32 %v, 3
  ret i32 %r
}
define i32 @dynamic(ptr %fn, i32 %x) {
  %v = call i32 %fn(i32 %x)
  %r = add i32 %v, 3
  ret i32 %r
}
define i32 @checked(ptr %p) {
  %v = load i32, ptr %p
  %r = add nsw i32 %v, 3
  ret i32 %r
}
