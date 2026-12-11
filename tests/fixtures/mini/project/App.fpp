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
}
