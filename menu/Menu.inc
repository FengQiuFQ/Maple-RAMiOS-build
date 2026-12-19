// SPDX-License-Identifier: MIT
// GOP/key menu adapted from SUlTlUS/hackios-oneplus-ace6-plq110@89072c19.
// Physical key reader: iidamie/hakios-device-ace6@31c961e (MIT).
#include <Protocol/GraphicsOutput.h>
#include <Library/ResetSystemLib.h>
#include "MenuFont.h"
typedef UINT8 uint8_t;
typedef UINT32 uint32_t;
typedef UINT64 uint64_t;
#define UINT32_MAX MAX_UINT32
#define UINT32_C(n) n##U
#define UINT64_C(n) n##ULL
#include "Ace6Buttons.h"

STATIC EFI_GRAPHICS_OUTPUT_PROTOCOL *MenuGop;
STATIC struct ace6_buttons_hw MenuButtons;
STATIC struct ace6_button_filter MenuFilter;
STATIC UINTN MenuWidth,MenuHeight,MenuLine;
STATIC CONST EFI_GRAPHICS_OUTPUT_BLT_PIXEL MenuBg={20,15,12,0};
STATIC CONST EFI_GRAPHICS_OUTPUT_BLT_PIXEL MenuCard={40,33,28,0};
STATIC CONST EFI_GRAPHICS_OUTPUT_BLT_PIXEL MenuSelected={90,65,30,0};
STATIC CONST EFI_GRAPHICS_OUTPUT_BLT_PIXEL MenuAccent={244,192,80,0};
STATIC CONST EFI_GRAPHICS_OUTPUT_BLT_PIXEL MenuWhite={245,245,245,0};
STATIC CONST EFI_GRAPHICS_OUTPUT_BLT_PIXEL MenuGray={180,174,167,0};
STATIC UINT32 MenuRead(VOID *C,UINT64 A){(VOID)C;return MmioRead32((UINTN)A);}
STATIC VOID MenuWrite(VOID *C,UINT64 A,UINT32 V){(VOID)C;MmioWrite32((UINTN)A,V);}
STATIC VOID MenuDelay(VOID *C,UINT32 Us){(VOID)C;MicroSecondDelay(Us);}
STATIC int MenuBegin(VOID *C){(VOID)C;return 1;}
STATIC VOID MenuEnd(VOID *C){(VOID)C;}
STATIC struct ace6_buttons_io MenuIo={NULL,MenuRead,MenuWrite,MenuDelay,MenuBegin,MenuEnd};

STATIC VOID MenuRect(UINTN X,UINTN Y,UINTN W,UINTN H,CONST EFI_GRAPHICS_OUTPUT_BLT_PIXEL *Color) {
  MenuGop->Blt(MenuGop,(VOID *)Color,EfiBltVideoFill,0,0,X,Y,W,H,0);
}
STATIC VOID MenuText(UINTN X,UINTN Y,CONST CHAR8 *Text,UINTN Scale,
  CONST EFI_GRAPHICS_OUTPUT_BLT_PIXEL *Fg,CONST EFI_GRAPHICS_OUTPUT_BLT_PIXEL *Bg) {
  STATIC CONST UINT64 Font[]=GLYPH_FONT;
  STATIC EFI_GRAPHICS_OUTPUT_BLT_PIXEL Pixels[5*8*12*8];
  for(;*Text&&X+5*Scale<=MenuWidth;Text++) {
    UINT8 C=(UINT8)*Text;if(C<32||C>126)continue;
    UINT64 Glyph=Font[C-32];
    for(UINTN Row=0;Row<12;Row++) {
      UINT32 Bits=(UINT32)(Row<6?Glyph>>32:Glyph);
      Bits>>=(Row%6)*5;
      for(UINTN Py=0;Py<Scale;Py++)for(UINTN Col=0;Col<5;Col++)for(UINTN Px=0;Px<Scale;Px++)
        Pixels[(Row*Scale+Py)*5*Scale+Col*Scale+Px]=(Bits&(1U<<Col))?*Fg:*Bg;
    }
    MenuGop->Blt(MenuGop,Pixels,EfiBltBufferToVideo,0,0,X,Y,5*Scale,12*Scale,0);
    X+=7*Scale;
  }
}
STATIC VOID MenuFlush(VOID) {
  WriteBackDataCacheRange((VOID *)(UINTN)MenuGop->Mode->FrameBufferBase,MenuGop->Mode->FrameBufferSize);
}
STATIC VOID MenuPage(CONST CHAR8 *Title,CONST CHAR8 *Footer) {
  MenuRect(0,0,MenuWidth,MenuHeight,&MenuBg);
  MenuText(64,MenuHeight/10,"MAPLE / ACE 6",4,&MenuAccent,&MenuBg);
  MenuText(64,MenuHeight/6,Title,5,&MenuWhite,&MenuBg);
  MenuText(64,MenuHeight*9/10,Footer,3,&MenuGray,&MenuBg);
  MenuLine=MenuHeight/3;
}
STATIC VOID MenuLog(CONST CHAR8 *Text) {
  if(MenuLine>MenuHeight*5/6) {
    MenuRect(64,MenuHeight/3,MenuWidth-128,MenuHeight/2+40,&MenuBg);
    MenuLine=MenuHeight/3;
  }
  MenuText(64,MenuLine,Text,2,&MenuGray,&MenuBg);MenuLine+=34;MenuFlush();
}
STATIC VOID MenuInfoLine(CONST CHAR8 *Format,...) {
  CHAR8 Text[192];VA_LIST Args;VA_START(Args,Format);
  AsciiVSPrint(Text,sizeof(Text),Format,Args);VA_END(Args);MenuLog(Text);
}
STATIC EFI_STATUS MenuKey(UINTN *Down) {
  unsigned Raw=0,Pressed=0,Released=0;*Down=0;
  if(!ace6_buttons_poll(&MenuIo,&MenuButtons,&Raw))return EFI_DEVICE_ERROR;
  ace6_buttons_sample(&MenuFilter,Raw,7,&Pressed,&Released);*Down=Pressed;return EFI_SUCCESS;
}
STATIC EFI_STATUS MenuWait(VOID) {
  for(;;) {
    UINTN Down;EFI_STATUS S=MenuKey(&Down);if(EFI_ERROR(S))return S;
    if(Down==1)return EFI_SUCCESS;MicroSecondDelay(20000);
  }
}
STATIC VOID MenuDraw(UINTN Choice) {
  STATIC CONST CHAR8 *Names[]={"USB RAM service","Hardware information","Restart"};
  STATIC CONST CHAR8 *Details[]={"16 MiB download and readback","CPU / GOP / UEFI memory map","Standard PSCI system reset"};
  MenuPage("RAM boot menu","Volume: move   Power: select");
  for(UINTN I=0;I<ARRAY_SIZE(Names);I++) {
    UINTN Y=MenuHeight/3+I*MenuHeight/8,H=MenuHeight/10;
    CONST EFI_GRAPHICS_OUTPUT_BLT_PIXEL *Bg=I==Choice?&MenuSelected:&MenuCard;
    MenuRect(64,Y,MenuWidth-128,H,Bg);
    if(I==Choice)MenuRect(64,Y,10,H,&MenuAccent);
    MenuText(100,Y+H/4,Names[I],4,&MenuWhite,Bg);
    MenuText(100,Y+H*2/3,Details[I],3,&MenuGray,Bg);
  }
  MenuFlush();
}
STATIC EFI_STATUS MenuChoose(UINTN *Choice) {
  MenuDraw(*Choice);
  for(;;) {
    UINTN Down;EFI_STATUS S=MenuKey(&Down);if(EFI_ERROR(S))return S;
    if(Down==2||Down==4){*Choice=(*Choice+(Down==2?2:1))%3;MenuDraw(*Choice);}
    else if(Down==1)return EFI_SUCCESS;
    MicroSecondDelay(20000);
  }
}
STATIC EFI_STATUS MenuHardware(VOID) {
  UINT64 El,Midr,Timer;
  __asm__ volatile("mrs %0, CurrentEL":"=r"(El));
  __asm__ volatile("mrs %0, MIDR_EL1":"=r"(Midr));
  __asm__ volatile("mrs %0, CNTFRQ_EL0":"=r"(Timer));
  EFI_GRAPHICS_OUTPUT_MODE_INFORMATION *Info=MenuGop->Mode->Info;
  MenuPage("Hardware information","Power: return to menu");
  MenuInfoLine("PLQ110 / SM8750 / 12 GB build profile");
  MenuInfoLine("EL=%Lu MIDR=%Lx CNTFRQ=%Lu",El>>2,Midr,Timer);
  MenuInfoLine("GOP %ux%u stride=%u format=%u",Info->HorizontalResolution,Info->VerticalResolution,Info->PixelsPerScanLine,Info->PixelFormat);
  MenuInfoLine("FB=%Lx bytes=%Lx",MenuGop->Mode->FrameBufferBase,(UINT64)MenuGop->Mode->FrameBufferSize);
  MemorySummary(MenuInfoLine);MenuFlush();return MenuWait();
}
STATIC EFI_STATUS MenuInit(VOID) {
  EFI_STATUS S=gBS->LocateProtocol(&gEfiGraphicsOutputProtocolGuid,NULL,(VOID **)&MenuGop);
  if(EFI_ERROR(S))return S;
  MenuWidth=MenuGop->Mode->Info->HorizontalResolution;MenuHeight=MenuGop->Mode->Info->VerticalResolution;
  (VOID)ace6_buttons_release(&MenuFilter);
  MenuPage("Physical key input","Volume: move   Power: select");
  if(!ace6_buttons_setup(&MenuIo,&MenuButtons)) {
    MenuInfoLine("Key setup code=%u phase=%u",MenuButtons.code,MenuButtons.phase);return EFI_DEVICE_ERROR;
  }
  MenuReady=TRUE;return EFI_SUCCESS;
}
