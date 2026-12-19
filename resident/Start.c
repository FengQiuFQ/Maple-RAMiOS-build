// SPDX-License-Identifier: MIT
#include <Uefi.h>
#include <Library/BaseLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/DxeServicesLib.h>
#include <Library/DxeServicesTableLib.h>
#include <Library/PrintLib.h>
#include <Library/SerialPortLib.h>
#include <Library/TimerLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include "BootArgs.h"
#include "BootVideo.h"
#include "WindowSize.h"
#define DARWIN_INPUT_COUNT 2
#define DARWIN_INPUT_RECORD_SIZE 32
#include "Darwin.inc"
STATIC VOID CopyRamdisk (VOID *, CONST VOID *, UINTN, BOOLEAN) __attribute__((unused));
#include "PackedRamdisk.h"

#define ACE6_KERNEL_BASE 0x900000000ULL
#define ACE6_KERNEL_END  0xA80000000ULL
#include "HighWindow.inc"

VOID EFIAPI DarwinEnter (UINT64 Args, UINT64 Entry, UINT64 Pa, UINT64 Size, UINT64 Fb, UINT64 FbBytes);
VOID EFIAPI DarwinFlush (UINT64 Memory, UINT64 Size);
extern CONST UINT8 DarwinEnterEnd[];

STATIC VOID Stage (CONST CHAR8 *Name, EFI_STATUS Status)
{
  CHAR8 Line[80];
  UINTN N = AsciiSPrint (Line, sizeof (Line), "\r\nMAPLE / %a: %r\r\n", Name, Status);
  SerialPortWrite ((UINT8 *)Line, N);
}

// This memory belongs to the loader, outside the high XNU DRAM window.
// The 128 MiB pool includes the original 128 KiB playback tail. Recording,
// sensor RPC, firmware metadata and compute tables each own separate pages.
STATIC EFI_STATUS ClaimPeripherals (DARWIN_BOOT_ARGS *Args, VOID *Map, UINTN MapBytes, UINTN Stride)
{
  CONST UINT64 HeapBytes = 12 * SIZE_1MB;
  CONST UINT64 Bytes = HeapBytes + SIZE_128MB + SIZE_256KB;
  for (UINTN At = 0; At < MapBytes; At += Stride) {
    EFI_MEMORY_DESCRIPTOR *D = (VOID *)((UINT8 *)Map + At);
    if (D->Type != EfiConventionalMemory || D->PhysicalStart >= 0x100000000ULL) continue;
    EFI_PHYSICAL_ADDRESS Base = ALIGN_VALUE (D->PhysicalStart, SIZE_4MB);
    if (Base + Bytes > 0x100000000ULL ||
        Base + Bytes > D->PhysicalStart + EFI_PAGES_TO_SIZE (D->NumberOfPages)) continue;
    EFI_STATUS Status = gBS->AllocatePages (AllocateAddress, EfiLoaderData, EFI_SIZE_TO_PAGES (Bytes), &Base);
    if (EFI_ERROR (Status)) return Status;
    UINT64 Low = Base + HeapBytes;
    UINT64 Capture = Low + SIZE_128MB;
    CHAR8 Tail[192];
    AsciiSPrint (Tail, sizeof (Tail),
      " lowdma=0x%Lx lowdma_mb=128 speaker=1 ac6cap=0x%Lx ac6rpc=0x%Lx ac6meta=0x%Lx ac6pt=0x%Lx ac6heap=0x%Lx",
      Low, Capture, Capture + SIZE_64KB, Capture + 3 * SIZE_64KB, Capture + 7 * SIZE_32KB, Base);
    return AsciiStrCatS (Args->CommandLine, sizeof (Args->CommandLine), Tail);
  }
  return EFI_OUT_OF_RESOURCES;
}

STATIC EFI_STATUS BootXnu (EFI_HANDLE Image)
{
  CONST UINT8 *Box = (CONST VOID *)0xA73FFFC0ULL;
  UINT8 *Tree = (VOID *)0xA73FB000ULL;
  UINT8 *Source = (VOID *)(UINTN)U64 (Box + 16);
  UINTN Bytes = U32 (Box + 8), TreeBytes = U32 (Tree + 8);
  UINTN TrustBytes = U32 (Box + 24);
  UINTN FirmwareBytes = U32 (Box + 36), FirmwareAt = 0;
  BOOLEAN Kiwi = CompareMem (Box, "AC6XNU07", 8) == 0;
  BOOLEAN Peripherals = Kiwi || CompareMem (Box, "AC6XNU06", 8) == 0;
  BOOLEAN HasData = Peripherals || CompareMem (Box, "AC6XNU05", 8) == 0;
  UINTN DataBytes = HasData ? U32 (Box + 60) : 0;
  UINTN InputBytes = Bytes + TrustBytes + FirmwareBytes + DataBytes;
  UINTN DataExpanded = 0;
  BOOLEAN DataPacked = FALSE;
  UINTN FirmwareOffsets[7], FirmwareLengths[7];
  UINTN FirmwareCount = Kiwi ? 7 : (Peripherals ? 6 : 4);
  STATIC CONST CHAR8 FirmwareNames[7][32] = {"Ace6Gmu", "Ace6Sqe", "Ace6Aqe", "Ace6Zap", "Ace6Adsp", "Ace6Sns", "Ace6Kiwi"};
  UINTN Offset = 0, Ramdisk = MAX_UINTN, Trust = MAX_UINTN, Addon = MAX_UINTN, Policy = MAX_UINTN;
  UINTN Excluded = MAX_UINTN, Capacity = 0, Inputs = MAX_UINTN;
  UINT64 Window = 0;
  BOOLEAN Packed = FALSE;
  STATIC UINT64 Map[8192];
  UINTN MapBytes = sizeof (Map), Key, Stride;
  UINT32 Version;
  EFI_STATUS Status;
  EFI_GRAPHICS_OUTPUT_PROTOCOL *Gop;
  DARWIN_BOOT_ARGS *Args;
  KERNEL Kernel;
  LAYOUT Layout;
  UINT64 Address, Entry;

  if ((!HasData && CompareMem (Box, "AC6XNU04", 8)) || CompareMem (Tree, "AC6TREE1", 8) ||
      TreeBytes > 16384 - 16 || (UINTN)Source < 0xA8000000ULL || (UINTN)Source >= 0xB8000000ULL ||
      InputBytes > 0xB8000000ULL - (UINTN)Source) return EFI_BAD_BUFFER_SIZE;
  if (CalculateCrc32 (Source, HasData ? InputBytes : Bytes) != U32 (Box + 12) ||
      CalculateCrc32 (Source + Bytes, TrustBytes) != U32 (Box + 28) ||
      CalculateCrc32 (Source + Bytes + TrustBytes, FirmwareBytes) != U32 (Box + 40) ||
      CalculateCrc32 (Tree + 16, TreeBytes) != U32 (Tree + 12)) return EFI_CRC_ERROR;
  Status = ParseKernel (Source, Bytes, &Kernel);
  Stage ("Mach-O", Status);
  if (EFI_ERROR (Status)) return Status;
  if (!AdtNode (Tree + 16, TreeBytes, &Offset, 0, 3, &Ramdisk, &Trust, &Addon, &Policy,
                &Window, &Packed, &Excluded, &Capacity, &Inputs) || Offset != TreeBytes ||
      Window != ACE6_KERNEL_END - ACE6_KERNEL_BASE || Trust == MAX_UINTN ||
      !IsZeroBuffer (Tree + 16 + Trust, 16) || !ValidTrustCaches (Source + Bytes, TrustBytes))
    return EFI_COMPROMISED_DATA;
  Stage ("TrustCache", EFI_SUCCESS);
  if (HasData) {
    if (!DataBytes || !Packed || Ramdisk == MAX_UINTN || !IsZeroBuffer (Tree + 16 + Ramdisk, 16) ||
        !RamdiskLayout (Source + Bytes + TrustBytes + FirmwareBytes, DataBytes, &DataExpanded, &DataPacked) ||
        !DataPacked) return EFI_COMPROMISED_DATA;
    Stage ("PackedRAMDisk", EFI_SUCCESS);
  }
  for (UINTN I = 0; I < FirmwareCount; ++I) {
    UINTN At = Peripherals ? ReadUnaligned16 ((CONST UINT16 *)(Box + 44 + I * 2)) : U32 (Box + 44 + I * 4);
    if (At < 36 || At > TreeBytes - 16 || (At & 3) ||
        CompareMem (Tree + 16 + At - 36, FirmwareNames[I], 32) ||
        U32 (Tree + 16 + At - 4) != 16 || U64 (Tree + 16 + At) != 0)
      return EFI_COMPROMISED_DATA;
    UINT64 Length = U64 (Tree + 16 + At + 8);
    if (!Length || Length > FirmwareBytes - FirmwareAt) return EFI_COMPROMISED_DATA;
    FirmwareOffsets[I] = At;
    FirmwareLengths[I] = (UINTN)Length;
    FirmwareAt = ALIGN_VALUE (FirmwareAt + Length, SIZE_16KB);
    if (FirmwareAt > FirmwareBytes) return EFI_COMPROMISED_DATA;
  }
  if (FirmwareAt != FirmwareBytes) return EFI_COMPROMISED_DATA;
  Stage ("Firmware", EFI_SUCCESS);

  // Keep the full DRAM window and the same L2 offset with 16 KiB pages.
  Address = ACE6_KERNEL_BASE + (Kernel.Base & (SIZE_32MB - 1));
  Entry = Address + (Kernel.Entry - Kernel.Base);
  // RELEASE XNU maps the original TrustCache as EXTRADATA below segLOWEST.
  PlaceImage (Address, &Kernel, TreeBytes, ALIGN_VALUE (DataBytes, EFI_PAGE_SIZE), 0, FirmwareBytes, 0, &Layout);
  if (HasData && Layout.Used > ACE6_KERNEL_END - Address) return EFI_BAD_BUFFER_SIZE;
  Layout.TrustCache = Address - ALIGN_VALUE (TrustBytes, SIZE_16KB);
  ZeroMem ((VOID *)(UINTN)Layout.TrustCache, Address + Layout.Used - Layout.TrustCache);
  for (UINTN I = 0; I < Kernel.Count; ++I) {
    CONST SEGMENT *S = &Kernel.Segments[I];
    CopyMem ((VOID *)(UINTN)(Address + (S->Address - Kernel.Base)), Source + S->FileOffset, S->FileSize);
  }
  Args = (VOID *)(UINTN)Layout.Args;
  Args->Revision = 2;
  Args->Version = 2;
  Args->VirtualBase = Kernel.Base - (Address - ACE6_KERNEL_BASE);
  Args->PhysicalBase = ACE6_KERNEL_BASE;
  Args->MemorySize = ACE6_KERNEL_END - ACE6_KERNEL_BASE;
  Args->MemorySizeActual = Args->MemorySize;
  Args->TopOfKernelData = Address + Layout.Used;
  Args->DeviceTree = Args->VirtualBase + (Layout.Tree - Args->PhysicalBase);
  Args->DeviceTreeLength = (UINT32)TreeBytes;
  CopyMem (Args->CommandLine, Box - sizeof (Args->CommandLine), sizeof (Args->CommandLine));
  CopyMem ((VOID *)(UINTN)Layout.Tree, Tree + 16, TreeBytes);
  CopyMem ((VOID *)(UINTN)Layout.TrustCache, Source + Bytes, TrustBytes);
  WriteUnaligned64 ((UINT64 *)(UINTN)(Layout.Tree + Trust), Layout.TrustCache);
  WriteUnaligned64 ((UINT64 *)(UINTN)(Layout.Tree + Trust + 8), TrustBytes);
  if (HasData) {
    CopyMem ((VOID *)(UINTN)Layout.Ramdisk, Source + Bytes + TrustBytes + FirmwareBytes, DataBytes);
    WriteUnaligned64 ((UINT64 *)(UINTN)(Layout.Tree + Ramdisk), Layout.Ramdisk);
    WriteUnaligned64 ((UINT64 *)(UINTN)(Layout.Tree + Ramdisk + 8), DataBytes);
  }
  CopyMem ((VOID *)(UINTN)Layout.Addon, Source + Bytes + TrustBytes, FirmwareBytes);
  FirmwareAt = 0;
  for (UINTN I = 0; I < FirmwareCount; ++I) {
    WriteUnaligned64 ((UINT64 *)(UINTN)(Layout.Tree + FirmwareOffsets[I]), Layout.Addon + FirmwareAt);
    FirmwareAt = ALIGN_VALUE (FirmwareAt + FirmwareLengths[I], SIZE_16KB);
  }
  Status = gBS->LocateProtocol (&gEfiGraphicsOutputProtocolGuid, NULL, (VOID **)&Gop);
  if (EFI_ERROR (Status)) return Status;
  Status = DarwinBootVideoFromGop (Gop, Args->Video);
  if (EFI_ERROR (Status)) return Status;
  // XNU boot.h: depth in bits 0..7, display scale minus one in bits 16..23.
  Args->Video[5] |= (UINT64)(U32 (Box + 32) - 1) << 16;
  CHAR8 Line[160];
  UINTN Length = AsciiSPrint (Line, sizeof (Line),
    "\r\nXNU entry %Lx  args %Lx  ADT %Lx  top %Lx\r\n",
    Entry, Layout.Args, Layout.Tree, Args->TopOfKernelData);
  SerialPortWrite ((UINT8 *)Line, Length);
  if (Peripherals) {
    Status = gBS->GetMemoryMap (&MapBytes, (VOID *)Map, &Key, &Stride, &Version);
    if (EFI_ERROR (Status)) return Status;
    Status = ClaimPeripherals (Args, Map, MapBytes, Stride);
    Stage ("Peripheral DMA", Status);
    if (EFI_ERROR (Status)) return Status;
    MapBytes = sizeof (Map);
  }
  Status = gBS->GetMemoryMap (&MapBytes, (VOID *)Map, &Key, &Stride, &Version);
  if (EFI_ERROR (Status)) return Status;
  Status = gBS->ExitBootServices (Image, Key);
  if (EFI_ERROR (Status)) return Status;
  // The low bridge still fetches instructions from DRAM after SCTLR_EL1 changes.
  DarwinFlush ((UINTN)DarwinEnter, (UINTN)DarwinEnterEnd - (UINTN)DarwinEnter);
  DarwinEnter (Layout.Args, Entry, Layout.TrustCache, Args->TopOfKernelData - Layout.TrustCache,
               Args->Video[0], Args->Video[2] * Args->Video[4]);
  CpuDeadLoop ();
  return EFI_ABORTED;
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
  EFI_STATUS Claim = OsHighWindow ();
  Stage ("Claim 6144 MiB", Claim);
  Status = gBS->StartImage (Child, NULL, NULL);
  if (EFI_ERROR (Status)) return Status;
  Status = EFI_ERROR (Claim) ? Claim : BootXnu (Image);
  Stage ("XNU handoff", Status);
  MicroSecondDelay (5000000);
  register UINT64 Fid __asm__ ("x0") = 0x84000009;
  __asm__ volatile ("dsb sy\n smc #0" : "+r"(Fid) : : "x1", "x2", "x3", "memory");
  CpuDeadLoop ();
  return EFI_ABORTED;
}
