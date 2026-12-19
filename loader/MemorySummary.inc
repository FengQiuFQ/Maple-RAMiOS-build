// SPDX-License-Identifier: MIT
STATIC VOID MemorySummary(VOID (*Line)(CONST CHAR8 *, ...)) {
  STATIC UINT64 Map[4096];
  UINTN Size=sizeof(Map),Key,Stride,Count=0,High=0;
  UINT32 Version;
  UINT64 Total=0,Largest=0,Base=0;
  EFI_STATUS S=gBS->GetMemoryMap(&Size,(VOID *)Map,&Key,&Stride,&Version);
  Line("EFI ALLOCATABLE MAP status=%r; conventional descriptors only\r\n",S);
  if(EFI_ERROR(S))return;
  for(UINTN At=0;At<Size;At+=Stride) {
    EFI_MEMORY_DESCRIPTOR *D=(VOID *)((UINT8 *)Map+At);
    if(D->Type!=EfiConventionalMemory)continue;
    UINT64 Bytes=EFI_PAGES_TO_SIZE(D->NumberOfPages);
    Count++;Total+=Bytes;
    if(Bytes>Largest){Largest=Bytes;Base=D->PhysicalStart;}
    if(D->PhysicalStart+Bytes>0x100000000ULL) {
      High++;Line("EFI HIGH base=%Lx bytes=%Lx\r\n",D->PhysicalStart,Bytes);
    }
  }
  Line("EFI FREE segments=%Lu total=%Lx high_segments=%Lu\r\n",(UINT64)Count,Total,(UINT64)High);
  Line("EFI LARGEST base=%Lx bytes=%Lx end=%Lx\r\n",Base,Largest,Base+Largest);
  Line("EFI map is firmware-advertised memory; it is not a physical DRAM inventory.\r\n");
}
