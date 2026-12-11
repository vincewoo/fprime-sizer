module Lib {
  active component Worker {
    async input port tick: Fw.Tick
    output port out: Fw.Tick
  }
  instance worker: Worker base id 0x1000 queue size depth
}
