// SPDX-License-Identifier: MIT
// Transfer-only service adapted from iidamie/hakios-device-ace6@31c961e (MIT).
#include <Uefi.h>
#include <IndustryStandard/Usb.h>
#include <Protocol/UsbFunctionIo.h>
#include <Library/BaseLib.h>
#include <Library/IoLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/CacheMaintenanceLib.h>
#include <Library/DxeServicesTableLib.h>
#include <Library/PrintLib.h>
#include <Library/SerialPortLib.h>
#include <Library/TimerLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include <UsbReport.h>
#include <UsbRamContract.h>
#include "MemorySummary.inc"
#include <WindowsUsbProperties.h>
#define CHUNK (256*1024)
STATIC EFI_USBFN_IO_PROTOCOL *Usb;
STATIC UINT8 *Rx,*Tx,*Ctrl;
STATIC EFI_PHYSICAL_ADDRESS DataBase;
STATIC UINT8 DevDesc[]={18,1,0,2,0,0,0,64,0x70,0x2a,0x0d,0xd0,0,1,1,2,3,1};
STATIC UINT8 Config[]={9,2,32,0,1,1,0,0xc0,50,9,4,0,0,2,0xff,0x42,3,0,7,5,1,2,0,2,0,7,5,0x81,2,0,2,0};
STATIC UINT8 Qualifier[]={10,6,0,2,0,0,0,64,1,0};
STATIC UINT8 MsString[]={18,3,'M',0,'S',0,'F',0,'T',0,'1',0,'0',0,'0',0,0x20,0};
STATIC UINT8 MsCompat[]={40,0,0,0,0,1,4,0,1,0,0,0,0,0,0,0,0,1,'W','I','N','U','S','B',0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0};
STATIC_ASSERT(sizeof(DevDesc)==18,"device descriptor size");
STATIC_ASSERT(sizeof(Config)==32,"configuration descriptor size");
STATIC_ASSERT(sizeof(MsCompat)==40,"MS compatibility descriptor size");
STATIC EFI_USB_ENDPOINT_DESCRIPTOR *Eps[2]={(VOID *)(Config+18),(VOID *)(Config+25)};
STATIC EFI_USB_INTERFACE_INFO Interface={(VOID *)(Config+9),Eps};
STATIC EFI_USB_INTERFACE_INFO *Interfaces[]={&Interface};
STATIC EFI_USB_CONFIG_INFO Configuration={(VOID *)Config,Interfaces};
STATIC EFI_USB_CONFIG_INFO *Configurations[]={&Configuration};
STATIC EFI_USB_DEVICE_INFO Device={(VOID *)DevDesc,Configurations};
STATIC BOOLEAN Configured,RxPending,TxPending,BlobValid;
STATIC EFI_USB_BUS_SPEED Speed=UsbBusSpeedHigh;
STATIC UINT64 Total,Received,BlobBytes,UploadAt,LastActivity,Frequency;
STATIC UINTN TxBytes;
STATIC UINT32 Crc,FinalCrc,CrcTable[256];
enum { Command,Download,Upload };
STATIC UINTN Phase;
#ifdef ACE6_MENU
#include "Menu.inc"
#endif
STATIC VOID Log(CONST CHAR8 *Format,...) {
  CHAR8 Buffer[256];VA_LIST Args;VA_START(Args,Format);UINTN N=AsciiVSPrint(Buffer,sizeof(Buffer),Format,Args);VA_END(Args);
#ifdef ACE6_MENU
  (VOID)N;MenuLog(Buffer);
#else
  SerialPortWrite((UINT8 *)Buffer,N);
#endif
}
STATIC EFI_STATUS Send(CONST VOID *Data,UINTN Bytes) {
  if(TxPending||Bytes>CHUNK)return EFI_NOT_READY;
  CopyMem(Tx,Data,Bytes);TxBytes=Bytes;
  EFI_STATUS S=Usb->Transfer(Usb,1,EfiUsbEndpointDirectionDeviceTx,&Bytes,Tx);
  if(!EFI_ERROR(S))TxPending=TRUE;return S;
}
STATIC EFI_STATUS Reply(CONST CHAR8 *Prefix,CONST CHAR8 *Text) {
  CHAR8 Message[64];UINTN A=AsciiStrLen(Prefix),B=AsciiStrLen(Text);
  if(A!=4||B>60)return EFI_INVALID_PARAMETER;
  CopyMem(Message,Prefix,4);CopyMem(Message+4,Text,B);return Send(Message,4+B);
}
STATIC EFI_STATUS Receive(VOID) {
  if(!Configured||RxPending||Phase==Upload)return EFI_SUCCESS;
  UINTN Bytes=Phase==Download?(UINTN)MIN((UINT64)CHUNK,Total-Received):64;
  if(!Bytes)return EFI_INVALID_PARAMETER;
  EFI_STATUS S=Usb->Transfer(Usb,1,EfiUsbEndpointDirectionDeviceRx,&Bytes,Rx);
  if(!EFI_ERROR(S))RxPending=TRUE;return S;
}
STATIC EFI_STATUS StallEndpoint(UINT8 Endpoint,EFI_USBFN_ENDPOINT_DIRECTION Direction,BOOLEAN State) {
  return Usb->SetEndpointStallState(Usb,Endpoint,Direction,&State);
}
STATIC VOID Control(CONST VOID *Data,UINTN Bytes,UINTN Requested) {
  UINTN N=MIN(Bytes,Requested);if(!N)return;
  if(N>512){StallEndpoint(0,EfiUsbEndpointDirectionDeviceTx,TRUE);return;}
  CopyMem(Ctrl,Data,N);EFI_STATUS S=Usb->Transfer(Usb,0,EfiUsbEndpointDirectionDeviceTx,&N,Ctrl);
  if(EFI_ERROR(S))Log("USB control transfer=%r\r\n",S);
}
STATIC VOID Setup(EFI_USB_DEVICE_REQUEST *R) {
  UINT8 Data[128]={0};UINTN N=0;BOOLEAN Known=FALSE;
  if(R->RequestType==0xc0&&R->Request==0x20&&R->Index==4){Control(MsCompat,sizeof(MsCompat),R->Length);return;}
  if((R->RequestType==0xc0||R->RequestType==0xc1)&&R->Request==0x20&&R->Index==5&&R->Value==0){Control(MsProperties,sizeof(MsProperties),R->Length);return;}
  if((R->RequestType&0x60)!=0)goto Stall;
  if(R->Request==USB_REQ_GET_DESCRIPTOR&&(R->RequestType&0x80)) {
    UINT8 Kind=(UINT8)(R->Value>>8),Index=(UINT8)R->Value;
    if(Kind==1){Control(DevDesc,sizeof(DevDesc),R->Length);return;}
    if(Kind==2||Kind==7){CopyMem(Data,Config,sizeof(Config));Data[1]=Kind;
      UINT16 Packet=Kind==7?(Speed==UsbBusSpeedFull?512:64):(Speed==UsbBusSpeedFull?64:512);
      Data[22]=(UINT8)Packet;Data[23]=(UINT8)(Packet>>8);Data[29]=(UINT8)Packet;Data[30]=(UINT8)(Packet>>8);Control(Data,sizeof(Config),R->Length);return;}
    if(Kind==6){Control(Qualifier,sizeof(Qualifier),R->Length);return;}
    if(Kind==3){
      if(Index==0){Data[0]=4;Data[1]=3;Data[2]=9;Data[3]=4;Control(Data,4,R->Length);return;}
      if(Index==0xee){Control(MsString,sizeof(MsString),R->Length);return;}
      CONST CHAR8 *String=Index==1?"HakiOS":Index==2?"Ace6 RAM USB":Index==3?"ACE6RAM01":NULL;
      if(!String)goto Stall;N=AsciiStrLen(String);if(N>60)goto Stall;Data[0]=(UINT8)(2+2*N);Data[1]=3;
      for(UINTN I=0;I<N;I++)Data[2+2*I]=(UINT8)String[I];Control(Data,2+2*N,R->Length);return;
    }
  }
  if(R->Request==USB_REQ_SET_CONFIG&&R->RequestType==0&&R->Length==0&&R->Value<=1){Configured=R->Value!=0;Known=TRUE;Log("USB configured=%u\r\n",Configured);if(Configured)Receive();}
  else if(R->Request==USB_REQ_GET_CONFIG&&(R->RequestType&0x80)){Data[0]=Configured;Control(Data,1,R->Length);return;}
  else if(R->Request==USB_REQ_GET_STATUS&&(R->RequestType&0x80)){Data[0]=(R->RequestType&0x1f)==0?1:0;Control(Data,2,R->Length);return;}
  else if(R->Request==USB_REQ_GET_INTERFACE&&(R->RequestType&0x80)){Control(Data,1,R->Length);return;}
  else if(R->Request==USB_REQ_SET_INTERFACE&&R->Value==0&&R->Length==0){Known=TRUE;if(Configured)Receive();}
  else if((R->Request==USB_REQ_CLEAR_FEATURE||R->Request==USB_REQ_SET_FEATURE)&&R->RequestType==2&&R->Value==0&&R->Length==0&&(R->Index&0x7f)<=1){
    StallEndpoint((UINT8)(R->Index&15),(R->Index&0x80)?EfiUsbEndpointDirectionDeviceTx:EfiUsbEndpointDirectionDeviceRx,R->Request==USB_REQ_SET_FEATURE);Known=TRUE;
  }
  if(Known)return;
Stall: StallEndpoint(0,EfiUsbEndpointDirectionDeviceTx,TRUE);
}
STATIC VOID UploadNext(VOID) {
  if(UploadAt==BlobBytes){Phase=Command;Reply("OKAY","");return;}
  UINTN Bytes=(UINTN)MIN((UINT64)CHUNK,BlobBytes-UploadAt);
  EFI_STATUS S=Send((VOID *)(UINTN)(DataBase+UploadAt),Bytes);if(!EFI_ERROR(S))UploadAt+=Bytes;
}
STATIC VOID CommandPacket(UINTN Bytes) {
  CHAR8 Cmd[65],Text[56];if(!Bytes||Bytes>64){Reply("FAIL","invalid command size");return;}
  CopyMem(Cmd,Rx,Bytes);Cmd[Bytes]=0;UINT64 Requested;
  if(ace6_usb_download(Rx,Bytes,&Requested)){
    BlobValid=FALSE;BlobBytes=0;Total=Requested;Received=0;Crc=0xffffffffU;Phase=Download;
    AsciiSPrint(Text,sizeof(Text),"%08x",(UINT32)Requested);Reply("DATA",Text);Receive();return;
  }
  if(AsciiStrnCmp(Cmd,"getvar:",7)==0){CONST CHAR8 *Name=Cmd+7;
    if(AsciiStrCmp(Name,"version")==0)Reply("OKAY","0.4");
    else if(AsciiStrCmp(Name,"product")==0)Reply("OKAY","ace6-ram-usb");
    else if(AsciiStrCmp(Name,"serialno")==0)Reply("OKAY","ACE6RAM01");
    else if(AsciiStrCmp(Name,"max-download-size")==0)Reply("OKAY","0x01000000");
    else if(AsciiStrCmp(Name,"ram-crc32")==0&&BlobValid){AsciiSPrint(Text,sizeof(Text),"%08x",FinalCrc);Reply("OKAY",Text);}
    else if(AsciiStrCmp(Name,"ram-bytes")==0&&BlobValid){AsciiSPrint(Text,sizeof(Text),"%Lx",BlobBytes);Reply("OKAY",Text);}
    else Reply("FAIL","unsupported or no complete image");
    return;
  }
  if(AsciiStrCmp(Cmd,"upload")==0&&BlobValid){Phase=Upload;UploadAt=0;AsciiSPrint(Text,sizeof(Text),"%08x",(UINT32)BlobBytes);Reply("DATA",Text);return;}
  Reply("FAIL","RAM transfer only; persistent commands denied");
}
STATIC VOID ReceivedPacket(UINTN Bytes) {
  if(Phase==Command){CommandPacket(Bytes);return;}
  if(Phase!=Download||!ace6_usb_chunk(Received,Bytes,Total)||Bytes>CHUNK){Phase=Command;BlobValid=FALSE;Reply("FAIL","invalid RAM data bounds");return;}
  VOID *Destination=(VOID *)(UINTN)(DataBase+Received);CopyMem(Destination,Rx,Bytes);
  WriteBackInvalidateDataCacheRange(Destination,Bytes);Crc=ace6_usb_crc(Crc,Destination,Bytes,CrcTable);Received+=Bytes;
  if(Received==Total){BlobBytes=Total;FinalCrc=~Crc;BlobValid=TRUE;Phase=Command;
    Log("ACE6 USB RAM RECEIVED bytes=%Lx crc32=%08x; no XNU executed.\r\n",BlobBytes,FinalCrc);Reply("OKAY","");}
  else Receive();
}
STATIC VOID LinkState(CONST CHAR8 *Tag,ACE6_USB_REPORT *Report) {
  UINTN B=(UINTN)ACE6_USB_CORE,Q=(UINTN)ACE6_USB_QSCRATCH;UINT32 Dsts=MmioRead32(B+0xc70c);
  Log("LINK[%a] DCTL=%08x DCFG=%08x DSTS=%08x state=%u halted=%u\r\n",Tag,MmioRead32(B+0xc704),MmioRead32(B+0xc700),Dsts,(Dsts>>18)&15,(Dsts>>22)&1);
  Log("WRAP[%a] CFG=%08x HS=%08x SS=%08x EXTRA=%08x MODE=%08x\r\n",Tag,MmioRead32(Q+8),MmioRead32(Q+0x10),MmioRead32(Q+0x30),MmioRead32(Q+0x1e4),MmioRead32(Q+0x210));
  UINT64 E=MmioRead32(B+0xc400)|((UINT64)MmioRead32(B+0xc404)<<32);
  Log("EVT[%a] base=%Lx size=%08x count=%08x seen=%Lu last=%08x\r\n",Tag,E,MmioRead32(B+0xc408),MmioRead32(B+0xc40c),Report->EventsSeen,Report->LastEvent);
  if(Report->Context.captured==3)Log("DMA[%a] CB_FSR=%08x GFSR=%08x BUSERR=%08x:%08x\r\n",Tag,MmioRead32((UINTN)Report->Context.cb_address+0x58),MmioRead32((UINTN)ACE6_USB_SMMU+0x48),MmioRead32(B+0xc134),MmioRead32(B+0xc130));
}
STATIC BOOLEAN ClaimWindow(VOID) {
  EFI_STATUS S=gBS->AllocatePages(AllocateAnyPages,EfiLoaderData,
    EFI_SIZE_TO_PAGES(ACE6_USB_MAX_DOWNLOAD),&DataBase);
  Log("USB RAM ALLOC base=%Lx bytes=%Lx status=%r\r\n",DataBase,
    (UINT64)ACE6_USB_MAX_DOWNLOAD,S);
  return !EFI_ERROR(S);
}
STATIC VOID ReportGate(ACE6_USB_REPORT *R) {
  struct ace6_usb_gate *G=&R->Gate;Log("USB GATE=%a phase=%u driver=%r\r\n",ace6_usb_gate_name(G->code),G->phase,R->Status);
  Log("CLOCK master=%08x utmi=%08x sleep=%08x cfg=%08x aggre=%08x\r\n",G->clocks[0],G->clocks[1],G->clocks[2],G->clocks[3],G->clocks[4]);
  if(G->phase>=2)Log("POWER gdsc=%08x reset=%08x phy_reset=%08x\r\n",G->gdsc,G->reset,G->phy_reset);
  if(G->phase>=3)Log("PHY common=%08x UTMI=%08x CTRL2=%08x\r\n",G->phy_common,G->phy_utmi,G->phy_ctrl2);
  if(G->phase>=4)Log("DWC3 ID=%08x USB2CFG=%08x\r\n",G->core_id,G->usb2_cfg);
  if(G->phase>=5)Log("SMMU ID0=%08x CR0=%08x matches=%u index=%u SMR=%08x S2CR=%08x\r\n",G->smmu_id0,G->smmu_cr0,G->matches,G->index,G->smr,G->s2cr);
  if(G->phase>=5)Log("SMMU SCAN groups=%u scanned=%u valid=%u\r\n",G->groups,G->scanned,G->valid);
  struct ace6_usb_context *C=&R->Context;
  if(C->captured){
    Log("USB CONTEXT=%a captured=%u ID1=%08x ID2=%08x\r\n",ace6_usb_context_name(C->code),C->captured,C->id1,C->id2);
    Log("CB bank=%u addr=%Lx page_shift=%u CBAR=%08x CBA2R=%08x\r\n",C->bank,C->cb_address,C->pgshift,C->cbar,C->cba2r);
    if(C->captured==3){
      Log("CB SCTLR=%08x TCR=%08x TCR2=%08x FSR=%08x GFSR=%08x\r\n",C->sctlr,C->tcr,C->tcr2,C->fsr,C->gfsr);
      Log("CB TTBR0=%Lx TTBR1=%Lx MAIR0=%08x MAIR1=%08x\r\n",C->ttbr0,C->ttbr1,C->mair0,C->mair1);
    }
  }
}
STATIC EFI_STATUS UsbService(BOOLEAN *Returned) {
  ACE6_USB_REPORT *Report=NULL;EFI_STATUS S;*Returned=FALSE;
  Configured=RxPending=TxPending=BlobValid=FALSE;Speed=UsbBusSpeedHigh;
  Phase=Command;Total=Received=BlobBytes=UploadAt=0;Rx=Tx=Ctrl=NULL;DataBase=0;
  Log("=== MAPLE PLQ110 USB RAM STAGE1; V38 TRANSPORT ===\r\n");
  MemorySummary(Log);
  S=gBS->LocateProtocol(&gAce6UsbReportProtocolGuid,NULL,(VOID **)&Report);
  if(EFI_ERROR(S))goto Done;
  if(!Report||Report->Magic!=ACE6_USB_REPORT_MAGIC){S=EFI_PROTOCOL_ERROR;goto Done;}ReportGate(Report);
  S=gBS->LocateProtocol(&gEfiUsbFunctionIoProtocolGuid,NULL,(VOID **)&Usb);
  if(EFI_ERROR(S))goto Done;
  if(Report->Gate.code!=UsbGateReady){S=EFI_NOT_READY;Log("USB gate is not ready.\r\n");goto Done;}
  if(!ClaimWindow()){S=EFI_OUT_OF_RESOURCES;goto Done;}
  S=Usb->AllocateTransferBuffer(Usb,CHUNK,(VOID **)&Rx);if(EFI_ERROR(S))goto Done;
  S=Usb->AllocateTransferBuffer(Usb,CHUNK,(VOID **)&Tx);if(EFI_ERROR(S))goto Done;
  S=Usb->AllocateTransferBuffer(Usb,512,(VOID **)&Ctrl);if(EFI_ERROR(S))goto Done;
  ace6_usb_crc_table(CrcTable);
  S=Usb->StartController(Usb);Log("USB StartController=%r\r\n",S);if(EFI_ERROR(S)){ReportGate(Report);goto Done;}
  S=Usb->ConfigureEnableEndpoints(Usb,&Device);Log("USB ConfigureEndpoints=%r\r\n",S);if(EFI_ERROR(S))goto Stop;
  Frequency=GetPerformanceCounterProperties(NULL,NULL);LastActivity=GetPerformanceCounter();
  UINT64 ServiceStart=LastActivity;UINTN DiagAt=0;STATIC CONST UINT32 DiagSeconds[]={3,10,30};
#ifdef ACE6_MENU
  UINT64 KeyAt=LastActivity;
#endif
  Log("QSCRATCH init=%u writes=%u CLK=%08x->%08x HS=%08x->%08x\r\n",Report->Wrapper.code,Report->Wrapper.writes,Report->Wrapper.before_general,Report->Wrapper.after_general,Report->Wrapper.before_hs,Report->Wrapper.after_hs);
  LinkState("START",Report);
  Log("ACE6 USB RAM SERVICE READY; serial=ACE6RAM01 max=01000000\r\n");
  for(;;){
#ifdef ACE6_MENU
    UINT64 Now=GetPerformanceCounter();
    if(Now-KeyAt>=Frequency/50){UINTN Down;KeyAt=Now;S=MenuKey(&Down);if(EFI_ERROR(S))break;if(Down==1){*Returned=TRUE;S=EFI_SUCCESS;break;}}
#endif
    EFI_USBFN_MESSAGE Message=EfiUsbMsgNone;EFI_USBFN_MESSAGE_PAYLOAD Payload;UINTN Size=sizeof(Payload);
    S=Usb->EventHandler(Usb,&Message,&Size,&Payload);if(EFI_ERROR(S)){Log("USB EventHandler=%r\r\n",S);break;}
    if(Message!=EfiUsbMsgNone)LastActivity=GetPerformanceCounter();
    if(Message==EfiUsbMsgSetupPacket)Setup(&Payload.udr);
    else if(Message==EfiUsbMsgBusEventSpeed){Speed=Payload.ubs;Log("USB speed=%u\r\n",Speed);}
    else if(Message==EfiUsbMsgBusEventReset||Message==EfiUsbMsgBusEventDetach){Configured=FALSE;RxPending=FALSE;TxPending=FALSE;BlobValid=FALSE;Phase=Command;Received=0;BlobBytes=0;Log("USB bus reset/detach\r\n");}
    else if(Message==EfiUsbMsgEndpointStatusChangedRx&&Payload.utr.EndpointIndex==1){RxPending=FALSE;
      if(Configured&&Payload.utr.TransferStatus==UsbTransferStatusComplete){
        if(Payload.utr.Buffer!=Rx||Payload.utr.BytesTransferred>CHUNK){S=EFI_PROTOCOL_ERROR;Log("USB RX buffer identity/bounds failed.\r\n");break;}
        ReceivedPacket(Payload.utr.BytesTransferred);
      }
      else if(Configured){Phase=Command;BlobValid=FALSE;Reply("FAIL","receive aborted");}
    }
    else if(Message==EfiUsbMsgEndpointStatusChangedTx&&Payload.utr.EndpointIndex==1){TxPending=FALSE;
      if(Payload.utr.TransferStatus!=UsbTransferStatusComplete||Payload.utr.BytesTransferred!=TxBytes||Payload.utr.Buffer!=Tx){Log("USB TX aborted/short\r\n");Phase=Command;BlobValid=FALSE;Receive();}
      else if(Phase==Upload)UploadNext();
      else Receive();
    }
    if(DiagAt<ARRAY_SIZE(DiagSeconds)&&GetPerformanceCounter()-ServiceStart>=Frequency*DiagSeconds[DiagAt]){LinkState(DiagAt==0?"3s":DiagAt==1?"10s":"30s",Report);DiagAt++;}
    if(Message==EfiUsbMsgNone){MicroSecondDelay(100);UINT64 Limit=Phase==Command?300:30;if(GetPerformanceCounter()-LastActivity>Frequency*Limit){S=EFI_TIMEOUT;Log("USB idle/data timeout; stopping controller.\r\n");break;}}
  }
Stop: LinkState("STOP",Report);
  Log("USB StopController=%r\r\n",Usb->StopController(Usb));
Done:
  if(Ctrl)Usb->FreeTransferBuffer(Usb,Ctrl);
  if(Tx)Usb->FreeTransferBuffer(Usb,Tx);
  if(Rx)Usb->FreeTransferBuffer(Usb,Rx);
  if(DataBase)gBS->FreePages(DataBase,EFI_SIZE_TO_PAGES(ACE6_USB_MAX_DOWNLOAD));
  return S;
}
EFI_STATUS EFIAPI Ace6UsbRamEntry(EFI_HANDLE Image,EFI_SYSTEM_TABLE *System) {
  (VOID)Image;(VOID)System;
#ifdef ACE6_MENU
  UINTN Choice=0;EFI_STATUS S=MenuInit();if(EFI_ERROR(S))return S;
  for(;;) {
    S=MenuChoose(&Choice);if(EFI_ERROR(S))break;
    if(Choice==0) {
      BOOLEAN Returned;MenuPage("USB RAM service","Power: stop USB and return to menu");
      S=UsbService(&Returned);if(Returned&&!EFI_ERROR(S))continue;
      MenuInfoLine("USB service ended: %r",S);MenuInfoLine("Power: return to menu");S=MenuWait();
    }
    else if(Choice==1)S=MenuHardware();
    else {MenuPage("Restart","Standard PSCI SYSTEM_RESET");MenuFlush();ResetCold();S=EFI_DEVICE_ERROR;break;}
    if(EFI_ERROR(S))break;
  }
  MenuInfoLine("Menu ended: %r",S);return S;
#else
  BOOLEAN Returned;EFI_STATUS S=UsbService(&Returned);
  Log("USB service ended: %r. Use hardware keys to restart.\r\n",S);
  for(;;){__asm__ volatile("wfi");}
#endif
}
