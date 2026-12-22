; A loop with back edges, an entry allocation and a switch with two edges
; from the same source to the same PHI. All are verified after splitting.
define i32 @updateLoop(ptr %base, i32 %count) {
entry:
  %len = and i32 %count, 7
  %slot = alloca i32, align 4
  store i32 %len, ptr %slot, align 4
  %limit = load i32, ptr %slot, align 4
  br label %body
body:
  %i = phi i32 [0, %entry], [%next, %body]
  %sum = phi i32 [0, %entry], [%value, %body]
  %p = getelementptr i32, ptr %base, i32 %i
  %v = load i32, ptr %p, align 4
  %value = add i32 %v, %sum
  store i32 %value, ptr %p, align 4
  %next = add nuw nsw i32 %i, 1
  %again = icmp ult i32 %i, %limit
  br i1 %again, label %body, label %done
done:
  ret i32 %value
}

define i32 @classify(ptr %p) {
entry:
  %x = load i32, ptr %p
  %k = and i32 %x, 3
  switch i32 %k, label %other [i32 0, label %out i32 1, label %out]
other:
  %v = xor i32 %x, 13
  store i32 %v, ptr %p
  br label %out
out:
  %r = phi i32 [%x, %entry], [%x, %entry], [%v, %other]
  ret i32 %r
}
