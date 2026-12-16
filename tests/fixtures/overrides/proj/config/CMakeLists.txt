# Project-wide overrides
register_fprime_config(
    ProjConfig
    CONFIGURATION_OVERRIDES
        "${CMAKE_CURRENT_LIST_DIR}/AcConstants.fpp"
        "${CMAKE_CURRENT_LIST_DIR}/TlmChanImplCfg.hpp"
        CommandDispatcherImplCfg.hpp
    INTERFACE
)
