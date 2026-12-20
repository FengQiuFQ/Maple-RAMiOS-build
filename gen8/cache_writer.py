# SPDX-License-Identifier: MIT
def once(text, old, new):
    assert text.count(old) == 1, old[:80]
    return text.replace(old, new, 1)


def cache_source(text):
    text = once(text, 'extern "C" {\n', '''struct NmAirCacheStore {
    std::string directory;
    NmAirCacheKey key;
    std::vector<uint8_t> file;
};

extern "C" {
''')
    start = text.index("NmAirCacheStatus nm_air_cache_store(")
    write_at = text.index("    const std::string sub = cache_subdir_path(cache_dir, *key);", start)
    end = text.index("\n}\n", write_at) + 3
    old_signature = ("NmAirCacheStatus nm_air_cache_store(const char *cache_dir,\n"
                     "                                    const NmAirCacheKey *key,\n"
                     "                                    const NmAirCompiledShader *shader) {\n")
    assert text[start:].startswith(old_signature)
    serialize = text[start + len(old_signature):write_at]
    writer = text[write_at:end]
    declarations = '''NmAirCacheStatus nm_air_cache_prepare_store(const char *cache_dir,
                                            const NmAirCacheKey *key,
                                            const NmAirCompiledShader *shader,
                                            NmAirCacheStore **out_store) {
    if (!out_store) return NM_AIR_CACHE_ERR_INVALID;
    *out_store = nullptr;
'''
    prepared = declarations + serialize + '''    *out_store = new NmAirCacheStore{cache_dir, *key, std::move(file_buf)};
    return NM_AIR_CACHE_PREPARED;
}

NmAirCacheStatus nm_air_cache_commit_store(const NmAirCacheStore *store) {
    const char *cache_dir = store->directory.c_str();
    const NmAirCacheKey *key = &store->key;
    const std::vector<uint8_t> &file_buf = store->file;
''' + writer + '''
void nm_air_cache_free_store(NmAirCacheStore *store) {
    delete store;
}

''' + old_signature + '''    NmAirCacheStore *store = nullptr;
    const NmAirCacheStatus prepared = nm_air_cache_prepare_store(cache_dir, key, shader, &store);
    if (prepared != NM_AIR_CACHE_PREPARED) return prepared;
    const NmAirCacheStatus written = nm_air_cache_commit_store(store);
    nm_air_cache_free_store(store);
    return written;
}
'''
    result = text[:start] + prepared + text[end:]
    # The validation/encoding and complete temp/write/fsync/rename sequence are unchanged.
    assert serialize in result and writer in result
    return result


def cache_header(text):
    text = once(text, "    NM_AIR_CACHE_STORED       = 2,\n",
        "    NM_AIR_CACHE_STORED       = 2,\n    NM_AIR_CACHE_PREPARED     = 3, /* independent bytes; not stored or a cache hit */\n")
    at = text.index("/* Convenience helper: check cache_dir first")
    return text[:at] + '''/* Prepare copies the directory, key, encoded reflection and IR3 into owned bytes.
 * PREPARED is not a hit or a durability result. Commit preserves store's atomic
 * write/fsync/rename sequence and returns its actual status. Free exactly once. */
typedef struct NmAirCacheStore NmAirCacheStore;
NmAirCacheStatus nm_air_cache_prepare_store(const char *cache_dir,
                                            const NmAirCacheKey *key,
                                            const NmAirCompiledShader *shader,
                                            NmAirCacheStore **out_store);
NmAirCacheStatus nm_air_cache_commit_store(const NmAirCacheStore *store);
void nm_air_cache_free_store(NmAirCacheStore *store);

''' + text[at:]


