module App {
  active component Consumer {
    async input port dataIn: Drv.ByteStreamData
    output port dataReturnOut: Fw.BufferSend
  }

  active component Worker {
    async input port pingIn: Svc.Ping drop
    output port pingOut: Svc.Ping
    output port comOut: Fw.Com
  }

  array Gains = [4] F32
  array Table = [64] U32

  passive component Settings {
    command recv port cmdIn
    command reg port cmdRegOut
    command resp port cmdResponseOut
    param get port prmGetOut
    param set port prmSetOut

    param MODE: U8 id 0x10
    param GAINS: Gains
    param LABEL: string size 40
    external param BIG_TABLE: Table
  }
}
