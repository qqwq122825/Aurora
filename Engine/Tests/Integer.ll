define i32 @curve(i32 %x) {
entry:
  %t = and i32 %x, 3
  switch i32 %t, label %other [
    i32 0, label %low
    i32 1, label %middle
    i32 2, label %high
  ]
low:
  %a = add i32 %x, 123
  br label %end
middle:
  %b = sub i32 %x, 80
  br label %end
high:
  %c = xor i32 %x, 85
  br label %end
other:
  %d = or i32 %x, 128
  br label %end
end:
  %r = phi i32 [ %a, %low ], [ %b, %middle ], [ %c, %high ], [ %d, %other ]
  ret i32 %r
}

define i32 @series(i32 %x) {
entry:
  %n = and i32 %x, 15
  br label %loop
loop:
  %i = phi i32 [ 0, %entry ], [ %next, %loop ]
  %sum = phi i32 [ %x, %entry ], [ %s, %loop ]
  %s = add i32 %sum, %i
  %next = add nuw nsw i32 %i, 1
  %again = icmp ult i32 %i, %n
  br i1 %again, label %loop, label %exit
exit:
  ret i32 %s
}

define i32 @untouched(i32 %v) {
  %a = add i32 %v, 8
  ret i32 %a
}

define i32 @memory(ptr %p) {
  %r = load i32, ptr %p
  ret i32 %r
}
