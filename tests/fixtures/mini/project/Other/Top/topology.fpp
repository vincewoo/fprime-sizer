# A second deployment in the same project. It redefines Deploy.Cfg.small, so it
# must be skipped when analyzing Deploy (or FPP reports a redefinition).
module Deploy {
  module Cfg {
    constant small = 999
  }
}
module Other {
  topology Other {
  }
}
