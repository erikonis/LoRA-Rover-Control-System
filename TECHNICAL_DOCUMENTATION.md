# LoRa Rover Control Network Technical Documentation

Status: draft
Date: 2026-05-06
Audience: instructors/graders

## 1. Problem definition

The project targets a practical multi-hop LoRa control network for a rover and related nodes, using Semtech SX1262 radios. The primary problem is to deliver low-latency control commands and basic telemetry over long distances where direct links can be unreliable, while operating under strict airtime constraints and low-power embedded hardware. The system must remain safe for motion control by validating commands and rejecting stale or malformed packets before any actuation. These goals are explicitly scoped in the project plan and onboarding materials, which emphasize a staged approach to multi-hop reliability, safety, and validation over novel complexity (see ARCHITECTURE.md, ONBOARDING.md, recycle/overview.md).

Key requirements derived from the existing project paperwork:

- Support controller, relay, and endpoint roles with a stable control topology rather than a fully general mesh (ARCHITECTURE.md, ONBOARDING.md).
- Maintain multi-hop delivery while avoiding unnecessary broadcast control traffic and stale command execution (ARCHITECTURE.md, toDevice/INFO.md).
- Keep protocol overhead low because LoRa airtime grows steeply with higher spreading factors (recycle/overview.md [web:5]).
- Ground topology choices and later adaptive-SF work in established literature: dynamic multi-hop LoRa protocol and ASFS adaptive SF research (recycle/overview.md [page:1][page:2]).

This definition frames the project as a control-focused, resource-constrained networking system where reliability and safety are the primary success criteria. The design decisions below prioritize deterministic behavior and bounded airtime rather than maximizing throughput or raw range.

## 2. System overview

The system is structured as a layered embedded firmware stack with an operational dashboard for configuration and control. The implemented architecture uses:

- A controller-relay-endpoint topology (controller is the only origin of application commands).
- A fixed-SF7 H/R/D packet protocol for routing and data.
- A network layer that manages neighbor discovery, routing, forwarding, and deduplication.
- Endpoint logic for safe command execution and actuator control.

This arrangement is explicitly described in the repo architecture and onboarding documents (ARCHITECTURE.md, ONBOARDING.md), and aligns with the project plan that separates radio, protocol, networking, and application responsibilities (recycle/overview.md [page:1]). The separation ensures that routing and SF logic do not leak into safety-critical application code and makes it easier to reuse the same firmware across controller, relay, and endpoint roles.

## 3. Topology design

### 3.1 Role-based topology

The topology is role-based and intentionally constrained. The network is not a flat mesh where every node can inject arbitrary traffic. Instead:

- Controller: the only node that accepts external commands (BLE or serial) and originates application traffic.
- Relay: participates in hello, routing, and forwarding, but does not originate application commands.
- Endpoint: receives addressed commands, executes them locally, and can return telemetry.
- Observer: optional passive role for monitoring.

This model limits command sources, reduces the risk of conflicting control, and aligns with the project plan to stage complexity rather than start with full mesh routing (recycle/overview.md [page:1][page:2]). The constrained topology also follows findings in multi-hop LoRa literature that excessive hops increase delay and interference; the project plan recommends a dynamic tree or one-to-two relay path as a practical first target (recycle/overview.md [page:1][page:2]).

### 3.2 Discovery and topology reporting

Topology management uses periodic control packets and local tables:

- Hello packets (H) announce reachability and role.
- Route advertisements (R) share reachable destinations with hop counts.
- Topology reports (T payloads within D packets) allow the controller to build a network-wide view.

Neighbor tables keep recent RSSI/SNR observations and role metadata, while route tables prefer lower hop counts and use hysteresis to avoid flapping. This is consistent with dynamic multi-hop LoRa protocol guidance where topology updates and relay selection are informed by repeated link-quality observations (recycle/overview.md [page:1]). The design deliberately avoids full flooding and emphasizes stable parent selection, in line with the project plan to maintain structured, debuggable routing logic.

### 3.3 Rationale

The topology decisions are logical for a control-focused LoRa network because they trade off reach for determinism and safety:

- A role-based topology prevents multiple control authorities and reduces failure modes in rover motion control.
- A dynamic tree with limited hops limits airtime growth and reduces collision risk, which is consistent with the literature showing multi-hop LoRa can become unstable when unchecked (recycle/overview.md [page:1][web:5]).
- By keeping topology management separate from adaptive-SF experimentation, the project follows the staged approach recommended in the plan (recycle/overview.md [page:1][page:2]).

## 4. Packet management and forwarding

### 4.1 Packet types and framing

The on-air protocol uses compact, fixed-SF7 packet types compatible with the project documentation:

- H: Hello packet announcing a reachable neighbor (H:<src>).
- R: Route advertisement with origin, forwarder, message id, and hop count (R:<orig>:<fwd>:<mid>:<hops>).
- D: Data packet carrying addressed payloads with routing fields and TTL (D:<src>:<dst>:<next_hop>:<mid>:<ttl>:<payload>).

Payloads within D include topology reports (T:), orientation packets (O:), role announcements (WELCOME), and endpoint commands (e.g., SERVO:). The packet taxonomy is documented in ARCHITECTURE.md and ONBOARDING.md, and the extended project notes provide wire-level flow and header semantics (recycle/explorations.md).

The compact format is a deliberate response to LoRa airtime constraints; smaller headers reduce transmission time and collision probability, especially at higher SF (recycle/overview.md [web:5]).

### 4.2 Forwarding and reliability controls

Forwarding is intentionally conservative:

- Unicast packets use the route table for next-hop selection.
- Route updates prefer lower hop counts; equal-hop changes require an RSSI margin.
- Duplicate data and route advertisements are dropped using message id caches.
- Broadcast control packets are dropped to avoid unintended actuation.
- DTN queueing is disabled for control payloads to avoid late execution of rover commands.
- TTL bounds hop count to limit loops and storms.

These controls are described in ARCHITECTURE.md and toDevice/INFO.md and align with the practical guidance in recycle/explorations.md. They are the minimum set of safety and stability mechanisms needed for a LoRa control mesh: without duplicate suppression and TTL, loops are possible; without control exclusion from DTN, the system can execute stale commands.

### 4.3 Rationale

Packet management choices are grounded in the constraints and the academic basis:

- LoRa airtime is the dominant resource; compact packet design directly improves responsiveness and network stability (recycle/overview.md [web:5]).
- The dynamic multi-hop protocol literature emphasizes structured control traffic and relay selection from repeated measurements; the H/R/D flow matches that model while keeping a simple implementation surface (recycle/overview.md [page:1]).
- The project plan separates adaptive SF from topology control because mixing both can create unstable feedback loops; keeping packet management fixed-SF7 at this stage preserves predictability (recycle/overview.md [page:1][page:2]).

## 5. Safety and control integrity

The rover acts on received commands only after validation and uses a watchdog to stop motion when command updates stop. This is emphasized in the project plan as a safety-first requirement: raw radio data must never directly drive actuators, and late or duplicate commands must be rejected (recycle/overview.md [page:1][page:2]). The architecture enforces this by keeping application logic separate from routing, using addressed commands only, and disallowing broadcast control.

## 6. Alignment with academic references

The project explicitly references and aligns with the following academic guidance:

- The 2022 dynamic multi-hop LoRa protocol provides a model for topology updates, relay selection, and structured control overhead, which motivates the role-based, distance-vector routing approach (recycle/overview.md [page:1]).
- The 2020 ASFS paper motivates future adaptive-SF work without heavy handshake overhead, which is intentionally deferred until fixed-SF7 routing is validated (recycle/overview.md [page:2]).
- Airtime and LoRa performance considerations motivate compact headers, limited hop counts, and conservative forwarding (recycle/overview.md [web:5]).

The project paperwork (ARCHITECTURE.md, ONBOARDING.md, recycle/overview.md, recycle/explorations.md, toDevice/INFO.md) consistently applies these principles by prioritizing stable multi-hop control, deterministic routing, and safe actuation boundaries.

## 7. Summary of logical design decisions

1. Role-based topology keeps control authority single-source and simplifies safety logic.
2. Fixed-SF7 protocol reduces variability and aligns with the staged validation plan.
3. Compact H/R/D packet format minimizes airtime and collision risk.
4. Conservative forwarding rules (TTL, dedup, DTN exclusions) prevent storms and stale actuation.
5. Adaptive-SF work is explicitly deferred until baseline reliability is proven, matching the literature-informed phased approach.

These decisions form a coherent, literature-backed design for a practical LoRa rover control network that prioritizes reliability, debuggability, and safety within LoRa constraints.
