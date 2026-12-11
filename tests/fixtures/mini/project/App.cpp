#include "App/ConsumerComponentAc.hpp"

namespace App {

void Consumer::dataIn_handler(FwIndexType portNum, Fw::Buffer& buffer, const Drv::ByteStreamStatus& status) {
    if (status == Drv::ByteStreamStatus::OP_OK) {
        this->process(buffer.getData(), buffer.getSize());
    }
    this->dataReturnOut_out(0, buffer);
}

}  // namespace App
