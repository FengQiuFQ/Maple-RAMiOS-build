# PLQ110 resident loader component

Build the [Ace 6 port](https://github.com/SUlTlUS/hackios-oneplus-ace6-plq110/tree/89072c191cee1c3472084d6248ee64d522401175) using its own `tools/ace6/mac/local/k90_loader_candidate.py` under Ubuntu 24.04 / LLVM 18. This generates the PLQ110-specific implementation from the K90 base, including its v4 loader identification, physical buttons, UFS interface and Android return path. The source and license pins accompany the EFI artifact.

`loader-candidate.efi` is an ARM64 EFI **application**, not a Mu firmware volume or a boot partition image. Its upstream OS profile is 23G90. It expects the upstream BDS, XNUP payload and reserved memory layout. Unlike the separate RAM diagnostic, the resident application includes persistent slot and storage operations. The build does not run it, select a slot, access a phone or package vendor files.

The generated `slot_choice.h` is included for comparing the actual detector with local boot headers. A positive identification does not establish whether a bootloader accepts an image or whether a slot switch works.
