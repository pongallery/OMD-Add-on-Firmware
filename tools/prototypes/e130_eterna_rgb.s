# Simulator-only dispatcher tail. The two native call displacements and
# local branch relocations are resolved by probe_mk3_color.py.
.text
.set rgb_table, 0x60932d00
start:
    # Reserve space below the dispatch parent's saved registers.
    add -16,sp
    mov a0,a3
    # Repeat the stock call with its original save mask and frame.
    .byte 0xdd
    .long 0
    .byte 0xf0, 52
    mov d0,(24,sp)
    mov d1,(4,sp)
    mov a0,(8,sp)
    mov a1,(12,sp)
    mov psw,d0
    mov d0,(20,sp)
    mov mdr,d0
    mov d0,(28,sp)
    # Check the exact mode word and default contrast before selecting tone.
    mov (4,a3),a0
    mov (8,a0),d0
    cmp 0x00030000,d0
    .byte 0xc9, done - . + 1
    movbu (1795,a0),d0
    cmp 0,d0
    .byte 0xc9, done - . + 1
    mov sp,a1
    add 16,a1
    .byte 0xdd
    .long 0
    .byte 0xf0, 24
    cmp 0x608d74ae,a0
    .byte 0xc9, done - . + 1
    # The verified tone selector also excludes alternate tone overrides.
    mov (12,a3),a2
    mov a2,a0
    add 128,a0
    mov rgb_table,a1
    mov 48,d1
copy_words:
    mov (a1),d0
    mov d0,(a0)
    inc4 a1
    inc4 a0
    add -1,d1
    .byte 0xc9, copy_words - . + 1
    mov (4,a2),d0
    and -4097,d0
    mov d0,(4,a2)
done:
    mov (28,sp),d0
    mov d0,mdr
    mov sp,a2
    add 16,a2
    mov (20,sp),d0
    mov d0,psw
    mov (24,sp),d0
    mov (4,sp),d1
    mov (8,sp),a0
    mov (12,sp),a1
    mov a2,sp
    ret [d2,d3,a2,a3],40
