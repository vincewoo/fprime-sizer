module Dep {
  instance timer: Svc.Timer base id 0x2000
  topology Dep {
    instance Lib.worker
    instance timer
  }
}
