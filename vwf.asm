        cpu     96C141
        maxmode on

; Cartridge addresses for the menu text engine and the generated font data.
NativeCell      equ     020A2D0h
NativeGlyph     equ     020A1E4h
NativeControl   equ     020A1FAh
Advances        equ     09E0380h
GlyphMasks      equ     09E0400h
ItemNames       equ     09E0A00h
ElementNames    equ     09E0F48h
BattleFoes      equ     0900000h
BattleMoves     equ     0904000h
SkillNames      equ     09E0F80h
PrologueTiles   equ     09EA000h

; Window state at XWA+0F: bit 7 enables the proportional font, bits 4-6
; hold the pixel offset into the current tile. The original flags use bits 1-2.
        org     09E0000h

DrawGlyph:
        bit     7,(XWA+0Fh)
        jr      nz,DrawProportional
        call    NativeCell
        jp      NativeGlyph

DrawProportional:
        call    NativeCell              ; XDE = current character RAM tile
        push    XIX
        push    XIZ
        ld      XIX,XWA
        ld      A,L
        sub     A,20h
        cp      A,95
        jr      c,ValidGlyph
        ld      A,31                    ; '?'
ValidGlyph:
        extz    WA
        extz    XWA
        ld      XHL,Advances
        ld      C,(XHL+WA)
        sll     4,XWA                   ; eight 16-bit rows per glyph
        ld      XHL,GlyphMasks
        add     XHL,XWA
        ld      A,(XIX+0Fh)
        and     A,70h
        srl     4,A
        add     C,A                     ; offset after this glyph
        sll     1,A                     ; each pixel is two bits
        ld      QC,A

        ld      B,0
        and     (XIX+0Fh),8Fh
        cp      C,8
        jr      c,StoreOffset
        ld      B,(XIX+04h)             ; window width in tiles
        bit     7,(XIX+0Eh)
        jr      nz,CheckRightEdge
        dec     2,B                     ; framed window's interior width
CheckRightEdge:
        dec     1,B
        cp      (XIX+06h),B
        scc     c,B                     ; B = 1 if a tile exists to the right
        inc     1,(XIX+06h)
StoreOffset:
        ld      A,C
        and     A,7
        sll     4,A
        or      (XIX+0Fh),A
        ld      C,8
DrawRow:
        ld      WA,(XHL+)
        ld      IZ,WA
        extz    XIZ
        sll     16,XIZ
        ld      A,QC
        or      A,A
        jr      z,ShiftedRow
        srl     A,XIZ
ShiftedRow:
        ld      WA,QIZ
        cpl     WA
        and     (XDE),WA
        bit     0,B
        jr      z,NextRow
        ld      WA,IZ
        cpl     WA
        and     (XDE+16),WA
NextRow:
        inc     2,XDE
        djnz    C,DrawRow
        ld      XWA,XIX
        pop     XIZ
        pop     XIX
        rcf
        ret

        org     09E00B0h

; The shop and carrier animate dialogue a glyph at a time. Read the window's
; resulting column to keep their cursor in step with the proportional font.
ShopColumn:
        ld      A,1
        call    020A1B4h
        ld      (06537h),C
        ret

ShopVwfOn:
        ld      HL,0FF08h
        jr      ShopTextMode
ShopVwfOff:
        ld      HL,0FF09h
ShopTextMode:
        ld      A,1
        call    020A1BFh
        jp      021E867h

ShopNewline:
        call    021E87Ch
        ld      A,1
        call    0209F82h
        and     (XWA+0Fh),8Fh
        jp      021E867h

; The typewriter's native name controls need a whole-tile cursor.
ShopAlign:
        ld      HL,0FF0Fh
        ld      A,1
        call    020A1BFh
        call    ShopColumn
        jp      021E867h

; FF 08 switches a text record to ASCII. Keep the original parser and all
; its existing control codes, clearing the fractional cursor on page changes.
        org     09E0100h

TextControl:
        cp      L,8
        jr      nz,CheckEndVwf
        and     (XWA+0Fh),8Fh
        set     7,(XWA+0Fh)
        scf
        ret
CheckEndVwf:
        cp      L,9
        jr      nz,CheckName
        and     (XWA+0Fh),0Fh
        scf
        ret
CheckName:
        cp      L,0Ah
        jp      z,DrawPlayerName
        cp      L,0Bh
        jp      z,DrawPartnerName
        cp      L,0Ch
        jp      z,DrawErelName
        cp      L,0Fh
        jp      z,FinishItemName
ExistingControl:
        cp      L,0
        jr      nz,CheckReset
        and     (XWA+0Fh),0Fh
        jr      Dispatch
CheckReset:
        cp      L,3
        jr      nc,Dispatch
        and     (XWA+0Fh),8Fh
Dispatch:
        ld      H,0
        extz    XHL
        sll     2,XHL
        jp      NativeControl

        org     09E0158h

; The trap has already converted its damage to packed decimal in XHL.
; Count the digits so the native printer does not add leading spaces.
ChestDamageText:
        ld      XWA,XHL
        ld      C,0
ChestDamageDigits:
        inc     1,C
        srl     4,XWA
        jr      nz,ChestDamageDigits
        ld      A,5
        call    022A835h
        ld      XHL,09E03F0h          ; EP suffix
        cp      DE,05014h            ; address of remaining HP
        jr      nz,ChestDamageSuffix
        ld      XHL,09E03E0h          ; HP suffix
ChestDamageSuffix:
        jp      022760Fh

; The opening crawl uses a separate text interpreter and a 128-tile ring.
; FF 80..87 + a byte draws one precomposed tile. The original tilemap update
; owns the ring cursor, and native controls still insert player names.
        org     09E0180h

PrologueControl:
        cp      A,80h
        jr      c,NativePrologue
        cp      A,88h
        jr      c,PrologueTile
NativePrologue:
        and     A,7
        sll     2,A
        jp      0224327h
PrologueTile:
        and     A,7
        ld      W,A
        ld      A,(XHL+)
        ld      (065B6h),XHL
        extz    XWA
        sll     4,XWA
        ld      XHL,PrologueTiles
        add     XHL,XWA
        ld      A,(065C1h)
        extz    WA
        add     WA,017Dh
        sll     4,WA
        add     WA,0A000h
        extz    XWA
        ld      XDE,XWA
        ld      BC,8
        ldirw   (XDE+),(XHL+)
        jp      02242EAh

        org     09E01D0h

; Enemy move IDs start at one. The native caller expects a string in XHL.
BattleMoveName:
        dec     1,HL
        extz    XHL
        sll     2,XHL
        add     XHL,BattleMoves
        ld      XHL,(XHL)
        rcf
        ret

        org     09E01E8h

; The crawl uses scroll plane 2, palette 15. Change its foreground entry.
ProloguePalette:
        ldw     (0837Ah),0F94h
        ld      BC,(065C2h)
        jp      02242EEh

        org     09E0200h

; Draw the saved player or partner name in the current proportional line.
; Kana still use the native font and start on the next tile boundary.
DrawPlayerName:
        ld      XBC,04FD5h
        jr      NextNameGlyph
DrawPartnerName:
        ld      XBC,04FDEh
        jr      NextNameGlyph
DrawErelName:
        ld      XBC,04FE8h
NextNameGlyph:
        ld      H,0
        ld      L,(XBC+)
        cp      L,0FFh
        jr      z,EndName
        push    XBC
        cp      L,0A4h
        jr      c,NameSymbol
        cp      L,0BEh
        jr      nc,NameDigit
        sub     L,0A4h-41h
        jr      ProportionalNameGlyph
NameDigit:
        cp      L,0C8h
        jr      nc,NameSymbol
        sub     L,0BEh-30h
        jr      ProportionalNameGlyph
NameSymbol:
        cp      L,0
        jr      nz,NativeNameGlyph
        ld      L,20h
ProportionalNameGlyph:
        call    020A1C3h
        jr      ContinueName
NativeNameGlyph:
        bit     4,(XWA+0Fh)
        jr      nz,AlignNameGlyph
        bit     5,(XWA+0Fh)
        jr      nz,AlignNameGlyph
        bit     6,(XWA+0Fh)
        jr      z,AlignedNameGlyph
AlignNameGlyph:
        inc     1,(XWA+06h)
AlignedNameGlyph:
        and     (XWA+0Fh),0Fh
        call    020A1C3h
        set     7,(XWA+0Fh)
ContinueName:
        pop     XBC
        jr      NextNameGlyph
EndName:
        scf
        ret

        org     09E0280h

; The game copies strings from these lookups into several menu buffers.
; Only the lookup changes. The original records and item IDs stay in ROM.
LookupItemName:
        cp      HL,338
        jr      nc,NativeItemName
        extz    XHL
        sll     2,XHL
        add     XHL,ItemNames
        ld      XHL,(XHL)
        ret
NativeItemName:
        extz    XHL
        sll     3,XHL
        add     XHL,02E1B12h
        ret

        org     09E02A0h

; English item names end with alignment while proportional mode is active.
; Dialogue disables that mode before its native wait-for-button control.
ShopItemEnd:
        bit     7,(04E92h)          ; window 1 text flags
        jp      nz,ShopAlign
        jp      021E7FAh

        org     09E02B0h

LookupSkillName:
        dec     1,HL
        cp      HL,32
        jr      nc,NativeSkillName
        extz    XHL
        sll     2,XHL
        add     XHL,SkillNames
        ld      XHL,(XHL)
        ret
NativeSkillName:
        extz    XHL
        sll     3,XHL
        add     XHL,02EF755h
        ret

        org     09E02D8h

; An item name may be followed by numbers, punctuation, or other text in
; the native font. Move to a fresh tile before resuming native drawing.
FinishItemName:
        ld      L,(XWA+0Fh)
        and     L,70h
        jr      z,ClearItemMode
        inc     1,(XWA+06h)
ClearItemMode:
        and     (XWA+0Fh),0Fh
        scf
        ret

        org     09E0300h

LookupElementName:
        ld      H,0
        cp      L,8
        jr      nc,NativeElementName
        extz    XHL
        sll     2,XHL
        add     XHL,ElementNames
        ld      XHL,(XHL)
        ret
NativeElementName:
        db      0DBh,08h,05h,00h        ; MUL HL,0005h
        jp      0212F84h

        org     09E0320h

; FE 20 normally copies the native name from the battle state. Expanded
; records for story enemies can exceed that fixed-size buffer.
BattleEnemyName:
        ld      A,(060A6h)
        push    XHL
        ld      L,A
        ld      H,0
        extz    XHL
        sll     2,XHL
        add     XHL,BattleFoes
        ld      XHL,(XHL)
        call    0213368h
        pop     XHL
        ret

        org     09E034Ch

; FF 0C uses bank $3E. FF 0D uses the first page of the second ROM bank.
; The original event walker still skips the full inline record up to FF 00.
StartEventText:
        inc     2,XHL
        cpw     (XHL),0CFFh
        jr      nz,CheckExpandedEvent
        ld      HL,(XHL+2)
        extz    XHL
        or      XHL,009E0000h
        jr      StartText
CheckExpandedEvent:
        cpw     (XHL),0DFFh
        jr      nz,StartText
        ld      HL,(XHL+2)
        extz    XHL
        or      XHL,00800000h
StartText:
        jp      020A2A8h
