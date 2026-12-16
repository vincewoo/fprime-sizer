add_fprime_subdirectory("${CMAKE_CURRENT_LIST_DIR}/SubConfig/")
register_fprime_module(AUTOCODER_INPUTS "${CMAKE_CURRENT_LIST_DIR}/Sub.fpp" DEPENDS SubConfig INTERFACE)
