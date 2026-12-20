; SPDX-License-Identifier: MIT
; The two AIR representations of one constexpr sampler, plus their shared slot.
target triple = "arm64-apple-macosx15.0.0"

@__air_sampler_state = internal addrspace(2) constant [2 x i64] [i64 2761, i64 0]

declare <4 x float> @air.sample_texture_2d.v4f32(ptr addrspace(1), ptr addrspace(2), <2 x float>)

define <4 x float> @sampler_raw(ptr addrspace(1) %texture, <2 x float> %uv) {
  %sample = call <4 x float> @air.sample_texture_2d.v4f32(ptr addrspace(1) %texture, ptr addrspace(2) inttoptr (i64 -9223372036854773047 to ptr addrspace(2)), <2 x float> %uv)
  ret <4 x float> %sample
}

define <4 x float> @sampler_listed(ptr addrspace(1) %texture, <2 x float> %uv) {
  %sample = call <4 x float> @air.sample_texture_2d.v4f32(ptr addrspace(1) %texture, ptr addrspace(2) @__air_sampler_state, <2 x float> %uv)
  ret <4 x float> %sample
}

define <4 x float> @sampler_mixed(ptr addrspace(1) %texture, <2 x float> %uv) {
  %raw = call <4 x float> @air.sample_texture_2d.v4f32(ptr addrspace(1) %texture, ptr addrspace(2) inttoptr (i64 -9223372036854773047 to ptr addrspace(2)), <2 x float> %uv)
  %listed = call <4 x float> @air.sample_texture_2d.v4f32(ptr addrspace(1) %texture, ptr addrspace(2) @__air_sampler_state, <2 x float> %uv)
  %sum = fadd <4 x float> %raw, %listed
  ret <4 x float> %sum
}

!air.fragment = !{!0, !1, !2}
!air.sampler_states = !{!8}
!0 = !{ptr @sampler_raw, !3, !4}
!1 = !{ptr @sampler_listed, !3, !4}
!2 = !{ptr @sampler_mixed, !3, !4}
!3 = !{!5}
!4 = !{!6, !7}
!5 = !{!"air.render_target", i32 0, !"air.arg_type_name", !"float4"}
!6 = !{i32 0, !"air.texture", !"air.location_index", i32 0, i32 1, !"air.arg_type_name", !"texture2d<float>", !"air.arg_name", !"texture"}
!7 = !{i32 1, !"air.fragment_input", !"user(uv)", !"air.arg_type_name", !"float2", !"air.arg_name", !"uv"}
!8 = !{!"air.sampler_state", ptr addrspace(2) @__air_sampler_state}
