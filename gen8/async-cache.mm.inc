// SPDX-License-Identifier: MIT
// One VS/FS pair: at most one writer and one admitted pending snapshot.
static dispatch_semaphore_t sNMV2AirCacheWriteSlots;

static dispatch_queue_t nm_v2_air_cache_writer_queue() {
    static dispatch_queue_t queue;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        queue = dispatch_queue_create("org.unixnu.NativeAdrenoMetal.air-cache-write",
            dispatch_queue_attr_make_with_qos_class(DISPATCH_QUEUE_SERIAL, QOS_CLASS_UTILITY, 0));
        sNMV2AirCacheWriteSlots = dispatch_semaphore_create(2);
    });
    return queue;
}

static void nm_v2_store_air_cache(const char *cacheDir, const NmAirCacheKey *key,
                                const NmAirCompiledShader *shader) {
    dispatch_queue_t queue = nm_v2_air_cache_writer_queue();
    dispatch_semaphore_t slots = sNMV2AirCacheWriteSlots;
    dispatch_semaphore_wait(slots, DISPATCH_TIME_FOREVER);
    NmAirCacheStore *pending = nullptr;
    const NmAirCacheStatus prepared = nm_air_cache_prepare_store(cacheDir, key, shader, &pending);
    if (prepared != NM_AIR_CACHE_PREPARED) {
        dispatch_semaphore_signal(slots);
        nm_v2_diag_logf("AIR cache prepare status=%d", (int)prepared);
        return;
    }
    dispatch_async(queue, ^{
        const NmAirCacheStatus stored = nm_air_cache_commit_store(pending);
        nm_air_cache_free_store(pending);
        if (stored != NM_AIR_CACHE_STORED) nm_v2_diag_logf("AIR cache store status=%d", (int)stored);
        dispatch_semaphore_signal(slots);
    });
}
