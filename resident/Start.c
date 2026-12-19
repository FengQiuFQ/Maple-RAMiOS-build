// SPDX-License-Identifier: MIT
#include <Uefi.h>
#include <Library/DxeServicesLib.h>
#include <Library/DxeServicesTableLib.h>
#include <Library/PrintLib.h>
#include <Library/SerialPortLib.h>
#include <Library/UefiBootServicesTableLib.h>

#define ACE6_KERNEL_BASE 0x900000000ULL
#define ACE6_KERNEL_END  0xA80000000ULL
#include "HighWindow.inc"

STATIC VOID Stage (CONST CHAR8 *Name, EFI_STATUS Status)
{
  CHAR8 Line[80];
  UINTN N = AsciiSPrint (Line, sizeof (Line), "\r\nMAPLE / %a: %r\r\n", Name, Status);
  SerialPortWrite ((UINT8 *)Line, N);
}

EFI_STATUS EFIAPI Ace6DiagnosticEntry (EFI_HANDLE Image, EFI_SYSTEM_TABLE *Table)
{
  EFI_GUID Guid = {0x6761479B, 0x9B11, 0x4A3C, {0xBC,0x80,0xAF,0xC5,0x5F,0xC2,0xE6,0x32}};
  EFI_HANDLE Child;
  VOID *Data;
  UINTN Size;
  EFI_STATUS Status;
  Stage ("DXE GOP", EFI_SUCCESS);
  Status = GetSectionFromAnyFv (&Guid, EFI_SECTION_RAW, 0, &Data, &Size);
  Stage ("Find return-a", Status);
  if (EFI_ERROR (Status)) return Status;
  Status = gBS->LoadImage (FALSE, Image, NULL, Data, Size, &Child);
  gBS->FreePool (Data);
  Stage ("LoadImage", Status);
  if (EFI_ERROR (Status)) return Status;
  Status = OsHighWindow ();
  Stage ("Claim 6144 MiB", Status);
  Status = gBS->StartImage (Child, NULL, NULL);
  Stage ("StartImage returned", Status);
  return Status;
}
