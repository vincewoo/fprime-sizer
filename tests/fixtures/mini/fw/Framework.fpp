# Minimal stand-ins for F´ framework definitions used by the test deployment.
constant FW_COM_BUFFER_MAX_SIZE = 512
constant FW_FILE_BUFFER_MAX_SIZE = 512
constant ComQueueComPorts = 2
constant ComQueueBufferPorts = 1

module Fpp {
  module ToCpp {
    enum Phases {
      configConstants
      configObjects
      instances
      initComponents
      configComponents
      regCommands
      readParameters
      loadParameters
      startTasks
      stopTasks
      freeThreads
      tearDownComponents
    }
  }
}

module Fw {
  type Buffer
  type ComBuffer
  port BufferGet($size: U32) -> Fw.Buffer
  port BufferSend(ref fwBuffer: Fw.Buffer)
  port Com(ref data: Fw.ComBuffer, context: U32)
}

module Drv {
  port ByteStreamData(ref buffer: Fw.Buffer, status: U8)

  passive component TcpClient {
    output port allocate: Fw.BufferGet
    output port deallocate: Fw.BufferSend
    output port $recv: Drv.ByteStreamData
    sync input port recvReturnIn: Fw.BufferSend
  }
}

module Svc {
  port Sched(context: U32)
  port Ping(key: U32)

  passive component BufferManager {
    guarded input port bufferGetCallee: Fw.BufferGet
    guarded input port bufferSendIn: Fw.BufferSend
  }

  passive component RateGroupDriver {
    output port CycleOut: [3] Svc.Sched
  }

  active component ActiveRateGroup {
    async input port CycleIn: Svc.Sched drop
    output port RateGroupMemberOut: [10] Svc.Sched
  }

  queued component Health {
    async input port PingReturn: [10] Svc.Ping
    sync input port Run: Svc.Sched
    output port PingSend: [10] Svc.Ping
  }

  active component TlmChan {
    async input port Run: Svc.Sched
    output port PktSend: Fw.Com
  }

  active component ComQueue {
    async input port comPacketQueueIn: [ComQueueComPorts] Fw.Com hook
    async input port bufferQueueIn: [ComQueueBufferPorts] Fw.BufferSend hook
  }
}
