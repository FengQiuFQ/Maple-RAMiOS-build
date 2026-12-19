// SPDX-License-Identifier: MIT
// GOP reporting follows iidamie/hakios-device-ace6@31c961e (MIT).
#include <Uefi.h>
#include <Protocol/GraphicsOutput.h>
#include <Library/BaseLib.h>
#include <Library/CacheMaintenanceLib.h>
#include <Library/PrintLib.h>
#include <Library/SerialPortLib.h>
#include <Library/UefiBootServicesTableLib.h>

STATIC VOID Line (CONST CHAR8 *Format, ...)
{
  CHAR8 Buffer[256];
  VA_LIST Args;
  VA_START (Args, Format);
  UINTN Length = AsciiVSPrint (Buffer, sizeof (Buffer), Format, Args);
  VA_END (Args);
  SerialPortWrite ((UINT8 *)Buffer, Length);
}

EFI_STATUS EFIAPI Ace6DiagnosticEntry (EFI_HANDLE Image, EFI_SYSTEM_TABLE *SystemTable)
{
  EFI_STATUS Status;
  EFI_GRAPHICS_OUTPUT_PROTOCOL *Gop;
  UINT64 El, Midr, Frequency;
  (VOID)Image;
  (VOID)SystemTable;
  __asm__ volatile ("mrs %0, CurrentEL" : "=r" (El));
  __asm__ volatile ("mrs %0, MIDR_EL1" : "=r" (Midr));
  __asm__ volatile ("mrs %0, CNTFRQ_EL0" : "=r" (Frequency));
  Line ("\r\n=== MAPLE PLQ110 GOP DIAGNOSTIC: DXE REACHED ===\r\n");
  Line ("EL=%Lu MIDR=%Lx CNTFRQ=%Lu\r\n", El >> 2, Midr, Frequency);
  Status = gBS->LocateProtocol (&gEfiGraphicsOutputProtocolGuid, NULL, (VOID **)&Gop);
  Line ("GOP status=%r\r\n", Status);
  if (EFI_ERROR (Status)) return Status;
  EFI_GRAPHICS_OUTPUT_MODE_INFORMATION *Info = Gop->Mode->Info;
  Line ("FB=%Lx bytes=%Lx %ux%u stride=%u format=%u\r\n",
    Gop->Mode->FrameBufferBase, (UINT64)Gop->Mode->FrameBufferSize,
    Info->HorizontalResolution, Info->VerticalResolution,
    Info->PixelsPerScanLine, Info->PixelFormat);
  // Use the installed GOP's own blitter and mode geometry.
  EFI_GRAPHICS_OUTPUT_BLT_PIXEL Colors[] = {
    {0, 0, 255, 0}, {0, 255, 0, 0}, {255, 0, 0, 0}, {255, 255, 255, 0}
  };
  UINTN Width = Info->HorizontalResolution / ARRAY_SIZE (Colors);
  UINTN Height = Info->VerticalResolution / 16;
  for (UINTN I = 0; I < ARRAY_SIZE (Colors); I++) {
    Status = Gop->Blt (Gop, &Colors[I], EfiBltVideoFill, 0, 0,
      I * Width, Info->VerticalResolution - Height, Width, Height, 0);
    Line ("MARKER %u=%r\r\n", (UINT32)I, Status);
  }
  WriteBackDataCacheRange ((VOID *)(UINTN)Gop->Mode->FrameBufferBase,
    Gop->Mode->FrameBufferSize);
  Line ("MAPLE GOP DIAGNOSTIC COMPLETE. Bottom bars: red green blue white.\r\n");
  for (;;) { __asm__ volatile ("wfi"); }
}
