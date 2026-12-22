define signext i8 @leaf(i8 zeroext %x) {
  %a = add i8 %x, 2
  ret i8 %a
}
define i8 @narrow(i8 %x) {
  %a = call signext i8 @leaf(i8 zeroext %x)
  ret i8 %a
}
declare i32 @outside(i32)
define i32 @externalSite(i32 %x) {
  %a = call i32 @outside(i32 %x)
  ret i32 %a
}
define i32 @indirect(ptr %f, i32 %x) {
  %a = call i32 %f(i32 %x)
  ret i32 %a
}
define i32 @recursive(i32 %x) {
  %a = call i32 @recursive(i32 %x)
  ret i32 %a
}
@v = global i32 42
define i32 @loadValue() {
  %a = load i32, ptr @v
  ret i32 %a
}
define i32 @memory() {
  %a = call i32 @loadValue()
  ret i32 %a
}
