#ifndef MINI_CFG_HPP_
#define MINI_CFG_HPP_
// Project override of framework config values
static const U16 BUFFERMGR_MAX_NUM_BINS = 1;  // only one bin allowed
enum {
    CMD_DISPATCHER_DISPATCH_TABLE_SIZE = 20,  // !< opcodes
    TLMCHAN_HASH_BUCKETS = FW_COM_BUFFER_MAX_SIZE / 4,
};
constexpr U32 SOME_DERIVED = CMD_DISPATCHER_DISPATCH_TABLE_SIZE * 2;
#define MINI_DEFINE 7
#endif
