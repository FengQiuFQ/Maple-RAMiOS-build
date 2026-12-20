/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Bind the pinned Adreno8 HFI ABI to the existing ArmCpu SPI provider. */
#include <IOKit/IOReturn.h>
#include <kern/kalloc.h>
#include <stdbool.h>
#include <stdint.h>

extern IOReturn armcpu_spi_attach(uint32_t intid, bool edge,
    void (*handler)(void *), void *context, uint32_t *readback, uint64_t *router);
extern IOReturn armcpu_spi_mask(uint32_t intid, bool masked);

kern_return_t gic_v3_spi_attach(uint32_t intid, bool edge,
    void (*handler)(void *, uint32_t), void *context);
void gic_v3_spi_mask(uint32_t intid);

struct ace6_hfi_irq {
    void (*handler)(void *, uint32_t);
    void *context;
    uint32_t intid;
};

static void
ace6_hfi_irq_dispatch(void *context)
{
    struct ace6_hfi_irq *irq = context;
    irq->handler(irq->context, irq->intid);
}

kern_return_t
gic_v3_spi_attach(uint32_t intid, bool edge,
    void (*handler)(void *, uint32_t), void *context)
{
    if (handler == NULL) {
        return KERN_INVALID_ARGUMENT;
    }
    struct ace6_hfi_irq *irq = kalloc_type(struct ace6_hfi_irq, Z_WAITOK);
    if (irq == NULL) {
        return KERN_RESOURCE_SHORTAGE;
    }
    *irq = (struct ace6_hfi_irq){ handler, context, intid };
    IOReturn result = armcpu_spi_attach(intid, edge, ace6_hfi_irq_dispatch,
        irq, NULL, NULL);
    if (result != kIOReturnSuccess) {
        kfree_type(struct ace6_hfi_irq, irq);
    }
    /* ArmCpu retains a successful registration until platform shutdown. */
    return result;
}

void
gic_v3_spi_mask(uint32_t intid)
{
    (void)armcpu_spi_mask(intid, true);
}
