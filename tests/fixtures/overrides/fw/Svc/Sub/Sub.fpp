module Sub {
  port Ping
  active component Worker {
    async input port ping: Ping
  }
  instance worker: Worker base id 0x100 \
    queue size SubConfig.QueueDepth \
    stack size 1024 \
    priority 10
}
