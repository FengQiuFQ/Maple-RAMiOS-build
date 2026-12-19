// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <metal_stdlib>
using namespace metal;

kernel void ace6_write_constant(device uint *output [[buffer(0)]])
{
    output[0] = 0x1234abcdu;
}
