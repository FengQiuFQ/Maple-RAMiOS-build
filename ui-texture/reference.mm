// SPDX-License-Identifier: MIT
// Reference rendering for the public UI shader pair. No device driver dependencies.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <cstdint>
#include <cstdio>
#include <vector>

int main(int argc, char **argv) {
    @autoreleasepool {
        if (argc != 2) return 64;
        id<MTLDevice> dev = MTLCreateSystemDefaultDevice();
        NSError *err = nil;
        id<MTLLibrary> lib = [dev newLibraryWithURL:[NSURL fileURLWithPath:[NSString stringWithUTF8String:argv[1]]] error:&err];
        if (!lib) { NSLog(@"%@", err); return 2; }
        MTLRenderPipelineDescriptor *p = [MTLRenderPipelineDescriptor new];
        p.vertexFunction = [lib newFunctionWithName:@"ace6_ui_texture_vertex"];
        p.fragmentFunction = [lib newFunctionWithName:@"ace6_ui_texture_fragment"];
        const auto fmt = MTLPixelFormatBGRA8Unorm;
        MTLRenderPipelineColorAttachmentDescriptor *color = p.colorAttachments[0];
        color.pixelFormat = fmt;
        color.blendingEnabled = YES;
        color.sourceAlphaBlendFactor = color.sourceRGBBlendFactor = MTLBlendFactorOne;
        color.destinationAlphaBlendFactor = color.destinationRGBBlendFactor = MTLBlendFactorOneMinusSourceAlpha;
        id<MTLRenderPipelineState> state = [dev newRenderPipelineStateWithDescriptor:p error:&err];
        if (!state) { NSLog(@"%@", err); return 3; }

        constexpr unsigned W=1290, H=2796;
        constexpr uint32_t src[]={0x80400000,0xc0006000,0x40000030,0x40201000,0xa0401050,0x80106040};
        auto make = ^id<MTLTexture>(NSUInteger w, NSUInteger h, MTLTextureUsage usage) {
            auto desc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:fmt width:w height:h mipmapped:NO];
            desc.storageMode = MTLStorageModeShared;
            desc.usage = usage;
            return [dev newTextureWithDescriptor:desc];
        };
        auto img = make(3,2,MTLTextureUsageShaderRead);
        auto dst = make(W,H,MTLTextureUsageRenderTarget);
        const float rgba[20] = {0,0,0,0, 0,0,0,0, 0,0,0,0, 0,0,0,0, .5f,1,.25f,1};
        auto tint = [dev newBufferWithBytes:rgba length:sizeof(rgba) options:MTLResourceStorageModeShared];
        [img replaceRegion:MTLRegionMake2D(0,0,3,2) mipmapLevel:0 withBytes:src bytesPerRow:12];
        auto sd = [MTLSamplerDescriptor new];
        sd.minFilter = sd.magFilter = MTLSamplerMinMagFilterNearest;
        sd.sAddressMode = sd.tAddressMode = MTLSamplerAddressModeClampToEdge;
        sd.lodMaxClamp = 0;
        auto pass = [MTLRenderPassDescriptor renderPassDescriptor];
        pass.colorAttachments[0].texture = dst;
        pass.colorAttachments[0].loadAction = MTLLoadActionClear;
        pass.colorAttachments[0].storeAction = MTLStoreActionStore;
        pass.colorAttachments[0].clearColor = MTLClearColorMake(24./255,48./255,72./255,96./255);
        auto q = [dev newCommandQueue];
        auto cb = [q commandBuffer];
        auto enc = [cb renderCommandEncoderWithDescriptor:pass];
        [enc setRenderPipelineState:state];
        [enc setScissorRect:MTLScissorRect{17,23,W-34,H-46}];
        [enc setFragmentTexture:img atIndex:0];
        [enc setFragmentBuffer:tint offset:64 atIndex:0];
        [enc setFragmentSamplerState:[dev newSamplerStateWithDescriptor:sd] atIndex:0];
        [enc drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
        [enc endEncoding];
        [cb commit];
        [cb waitUntilCompleted];
        if (cb.status != MTLCommandBufferStatusCompleted) { NSLog(@"%@", cb.error); return 4; }
        std::vector<uint32_t> pixels(W*H);
        [dst getBytes:pixels.data() bytesPerRow:4*W fromRegion:MTLRegionMake2D(0,0,W,H) mipmapLevel:0];
        // All source R and B bytes divide exactly by 2 and 4 respectively.
        constexpr unsigned shiftBGRA[]={2,0,1,0};
        unsigned errors[7]={}, counts[7]={};
        uint32_t expected[7]={}, sample[7]={};
        for (unsigned i=0;i<7;i++) {
            uint32_t s=i<6 ? src[i] : 0;
            double weight = 1.0-double(s>>24)/255.;
            for (unsigned c=0;c<4;c++) {
                unsigned value=(((s>>(8*c))&255)>>shiftBGRA[c]) + (c==3 ? 96 : 72-24*c)*weight+0.5;
                expected[i]|=value<<(8*c);
            }
        }
        unsigned total=0;
        for (unsigned y=0;y<H;y++) for (unsigned x=0;x<W;x++) {
            unsigned i=(x<17 || x>=W-17 || y<23 || y>=H-23) ? 6 : y/(H/2)*3+x/(W/3);
            auto word=pixels[y*W+x];
            if (!counts[i]++) sample[i]=word;
            if (word!=expected[i]) { errors[i]++; total++; }
        }
        printf("device=%s status=%lu pixels=%zu mismatches=%u\n",dev.name.UTF8String,
               (unsigned long)cb.status,pixels.size(),total);
        for (unsigned i=0;i<7;++i)
            printf("cell=%u expected=%08x observed=%08x count=%u mismatches=%u\n",
                   i,expected[i],sample[i],counts[i],errors[i]);
        return total!=0;
    }
}
