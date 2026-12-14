module Deploy {

  module Cfg {
    constant small = 256
    constant workerQueue = 10
  }

  instance driver: Drv.TcpClient base id 0x0100

  instance pool: Svc.BufferManager base id 0x0200 {
    phase Fpp.ToCpp.Phases.configComponents """
    Svc::BufferManager::BufferBins bins;
    bins.bins[0].bufferSize = Deploy::Cfg::small;
    bins.bins[0].numBuffers = 4;
    bins.bins[1].bufferSize = 128;
    bins.bins[1].numBuffers = 2;
    Deploy::pool.setup(1, 0, mallocator, bins);
    """
  }

  instance consumer: App.Consumer base id 0x0300 queue size 3 stack size 16 * 1024 priority 30

  instance w1: App.Worker base id 0x0400 queue size Cfg.workerQueue stack size 8192 priority 20
  instance w2: App.Worker base id 0x0500 queue size Cfg.workerQueue stack size 8192 priority 20
  instance w3: App.Worker base id 0x0600 queue size Cfg.workerQueue stack size 8192 priority 20
  instance w4: App.Worker base id 0x0700 queue size Cfg.workerQueue stack size 8192 priority 20

  instance $health: Svc.Health base id 0x0800 queue size 2

  instance rgDriver: Svc.RateGroupDriver base id 0x0900
  instance rg1: Svc.ActiveRateGroup base id 0x0A00 queue size 4 stack size 8192 priority 10
  instance rg2: Svc.ActiveRateGroup base id 0x0B00 queue size 4 stack size 8192 priority 20

  instance tlm: Svc.TlmChan base id 0x0C00 queue size 5 stack size 8192 priority 15

  instance settings: App.Settings base id 0x0E00

  instance comQueue: Svc.ComQueue base id 0x0D00 queue size 10 stack size 8192 priority 25 {
    phase Fpp.ToCpp.Phases.configComponents """
    Svc::ComQueue::QueueConfigurationTable configurationTable;
    configurationTable.entries[0].depth = 1;
    configurationTable.entries[0].priority = 0;
    configurationTable.entries[ComQueueComPorts + 0].depth = 3;
    configurationTable.entries[ComQueueComPorts + 0].priority = 1;
    Deploy::comQueue.configure(configurationTable, 0, mallocator);
    """
  }

  topology Deploy {
    instance driver
    instance pool
    instance consumer
    instance w1
    instance w2
    instance w3
    instance w4
    instance $health
    instance rgDriver
    instance rg1
    instance rg2
    instance tlm
    instance comQueue
    instance settings

    connections Data {
      driver.allocate -> pool.bufferGetCallee
      driver.deallocate -> pool.bufferSendIn
      driver.$recv -> consumer.dataIn
      consumer.dataReturnOut -> driver.recvReturnIn
    }

    connections Health {
      w1.pingOut -> $health.PingReturn[0]
      w2.pingOut -> $health.PingReturn[1]
      w3.pingOut -> $health.PingReturn[2]
      w4.pingOut -> $health.PingReturn[3]
      $health.PingSend[0] -> w1.pingIn
      $health.PingSend[1] -> w2.pingIn
      $health.PingSend[2] -> w3.pingIn
      $health.PingSend[3] -> w4.pingIn
    }

    connections RateGroups {
      rgDriver.CycleOut[0] -> rg1.CycleIn
      rgDriver.CycleOut[1] -> rg2.CycleIn
      rg1.RateGroupMemberOut[0] -> tlm.Run
      rg2.RateGroupMemberOut[0] -> $health.Run
    }

    connections Downlink {
      tlm.PktSend -> comQueue.comPacketQueueIn[0]
      w1.comOut -> comQueue.comPacketQueueIn[1]
    }
  }
}
