# Simulation of Larger Networks

Follow-up of December 2026. The project was submitted in May 2026 and tested with a few boards on a
desk (tag `submitted`). This folder examines what happens in networks that could not be built: up to 25 nodes,
paths of up to five hops, and relays that fail.

## Method

The simulator runs the firmware itself. Every node loads its own copy of `toDevice/mesh_core.py` and of the
driver `toDevice/sx1262.py`. Only the clock, the random numbers, and the SPI chip are replaced.

| Part | Model |
|---|---|
| Transmission time | formula of Semtech AN1200.13 for SF7, 125 kHz, coding rate 4/5 |
| Signal strength | log-distance model, a fixed deviation for each link, and a small one for each packet |
| Reception | possible down to -7.5 dB signal-to-noise ratio, which is about -124 dBm |
| Collisions | a packet is lost if another one overlaps it and is not at least 6 dB weaker |
| Sending | a node that sends or waits in the driver does not hear anything |

With three nodes at desk distance, the simulated firmware behaves as the boards in the report did: a node is
known in less than 10 s, and an answer over one hop takes 117 ms (report: below 200 ms).

The two sections on the size of the network and on the failure of a relay examine the firmware as submitted and the options
that were added to it (commit `ecf8566`). The section [Stability](#stability) describes faults that were found and
repaired afterwards.

Node 1 is the controller. After 300 s, in which the nodes find their routes, it sends a short message every 5 s
to each of the other nodes in turn. The networks are random, with about 1.5 km² for each node, and each node can be
reached over five hops or fewer. Every method runs in the same networks.

| Method | Description |
|---|---|
| signal | firmware as submitted, routing by signal strength |
| hops | firmware as submitted, routing by number of hops |
| confirmed | `HOP_CONFIRM`: each hop is confirmed, repeated up to three times, then sent over another neighbour |
| reliable | confirmed, and `LINK_MARGIN`: links close to the limit of the range are avoided |
| calm | reliable, and an unstable network does not shorten its beacon intervals |
| flood | no routes and no beacons, nodes repeat each message with the probability of the firmware |
| plain flood | no routes and no beacons, each node repeats each message once |

## Results

### Size of the network

Messages that arrived, mean of 10 networks for each size:

| Nodes | signal | hops | confirmed | reliable | calm | flood | plain flood |
|---|---|---|---|---|---|---|---|
| 5 | 92 % | 92 % | 100 % | 100 % | 100 % | 96 % | 99 % |
| 10 | 70 % | 72 % | 98 % | 97 % | 99 % | 98 % | 99 % |
| 15 | 50 % | 53 % | 96 % | 94 % | 96 % | 99 % | 99 % |
| 20 | 39 % | 37 % | 83 % | 84 % | 84 % | 99 % | 99 % |
| 25 | 38 % | 38 % | 85 % | 86 % | 86 % | 99 % | 100 % |

Sum of the time in which the nodes send, as a share of the whole time. Nodes that do not hear each other can
send at once, so the sum can exceed 100 %:

| Nodes | signal | confirmed | calm | plain flood |
|---|---|---|---|---|
| 10 | 32 % | 35 % | 29 % | 7 % |
| 20 | 92 % | 96 % | 84 % | 16 % |
| 25 | 126 % | 131 % | 113 % | 21 % |

1. The submitted firmware loses many messages as soon as a path has several hops: 75 % arrive over one hop, 46 %
   over two, and 32 % over three (networks of 10 to 25 nodes). A lost packet is not repeated on the way.
2. Confirmation of each hop raises this to 99 %, 96 %, and 85 %.
3. The network is filled by its own management. With 20 nodes, messages take 1.5 % of the time, while hello packets,
   route advertisements, and topology reports take 90 %. This traffic grows faster than the number of nodes and
   limits the size of the network to about 15 nodes.
4. At this rate of messages, flooding without any routes delivers more, and it occupies the channel for a
   sixth of the time. Routes would pay off when messages are frequent. At one command every five seconds they do not.

### Failure of a relay

In 14 networks of 12 nodes, the first relay of a working path was switched off, and a message followed every 3 s:

| Method | Arrived in the 5 minutes after the failure | First arrival after the failure, median (range) |
|---|---|---|
| signal | 43 % | 48 s (0 to 138 s) |
| hops | 42 % | 32 s (0 to 138 s) |
| confirmed | 73 % | 5 s (0 to 40 s) |
| reliable | 71 % | 3 s (0 to 14 s) |
| calm | 80 % | 3 s (0 to 14 s) |

Networks count only if every method had a working path before the failure, which excludes 10 of 24.

### Stability

Nodes that were switched on disappeared from the map of the dashboard, and messages were lost although a way existed.
`stability.py` reproduces this with four small networks and three events, and compares the firmware before and after the repair:

| Case | Measure | Before | After |
|---|---|---|---|
| Desk, 4 nodes | beacons lost at the controller | 36 % | 1 % |
| | longest time without a beacon of a node | 190 s | 50 s |
| Chain, 4 nodes | beacons lost | 19 % | 5 % |
| Demo, 6 nodes | beacons lost | 44 % | 4 % |
| | longest time without a beacon of a node | 260 s | 55 s |
| Weak links, 5 nodes | beacons lost | 29 % | 2 % |
| | messages delivered | 93 % | 100 % |
| Direct link breaks, a relay hears both | messages delivered in the next 4 minutes | 63 % | 100 % |
| Node starts again | its next 12 messages delivered | 51 % | 100 % |
| Commands to the rover | confirmed at the dashboard, one attempt for each | 96 % | 100 % |

Seven faults caused this:

1. **Beacons at the same moment.** The nodes changed their beacon mode in the same second and then sent at equal intervals, so
   the same beacons covered each other every time. The intervals are now partly random, and a node listens first.
2. **No quiet network.** Every beacon of the controller woke all nodes from the QUIET mode, which started the cycle again
   every two minutes. Now only a controller that does not know the node wakes it.
3. **Old routes.** A route over a broken link was kept for up to three minutes, although a fresh one was known. An unconfirmed
   route now gives way after 45 s, and `HOP_CONFIRM`, which is now switched on, leaves it after three attempts.
4. **New messages taken for old ones.** A node counts its messages from 1 after a restart, and the others remembered these
   numbers. They now also compare the content and forget a number after 60 s.
5. **Short memory.** Reports of distant nodes expired after 30 s, the interval at which quiet nodes send them.
6. **One confirmation for all.** The endpoint sent the last confirmation of a command to all nodes, which is neither confirmed
   nor repeated. It now goes to the sender of the command.
7. **Received packets thrown away.** The radio chip forgets a packet when the node sends before reading it, for example after
   the pause before a relay forwards something. This affected 5 % of all received packets with 5 nodes and 8 % with 20, among
   them every ninth route advertisement. The firmware now reads the packet first. In 22 networks of 25 nodes, 93 % instead of
   87 % of the messages arrived. In networks of 20 nodes there was no difference.

### Cost of the protection

With a [key](../docs/protocol.md#protection-with-a-key-optional), every packet is nine bytes longer. A command for the
servo takes 72 ms instead of 57 ms, a short route advertisement 51 ms instead of 41 ms. The method confirmed, mean of
10 networks for each size:

| Nodes | Arrived | Arrived, with key | Median delay | Median delay, with key | Time sent | Time sent, with key |
|---|---|---|---|---|---|---|
| 5 | 100 % | 100 % | 90 ms | 110 ms | 10 % | 12 % |
| 10 | 98 % | 98 % | 237 ms | 328 ms | 35 % | 40 % |
| 15 | 96 % | 92 % | 500 ms | 737 ms | 65 % | 77 % |

Up to 10 nodes the key costs little. With 15 nodes the channel is already filled by the management of the network, and
the longer packets reduce the delivery.

## Limits

- The repairs described under Stability, `HOP_CONFIRM`, `LINK_MARGIN` and the key passed the simulation and the tests in
  `tests/`, and were not run on boards. `LINK_MARGIN` and the key are switched off by default.
- The model does not contain the time that CircuitPython needs for calculations and for collecting garbage,
  other senders in the band, or obstacles.
- The differences between confirmed, reliable, and calm are smaller than the variation between the networks.
- The legal limits on transmission time in the band were not considered.

## Use

```
pip install greenlet
python simulation/experiments.py size       # about 15 minutes with three processes
python simulation/experiments.py failure    # about 4 minutes
python simulation/experiments.py key        # about 1 minute
python simulation/record.py                 # recording for the demonstration on the website
python simulation/stability.py                       # about 15 seconds
python simulation/stability.py folder/of/another/version   # the same cases with its firmware
python tests/test_hop_confirm.py
```

The raw results are in `results/`.
