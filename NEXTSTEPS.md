# 🚀 Production Evolution & Engineering Roadmap (NEXTSTEPS.md)

This document tracks the production-grade architectural enhancements, security upgrades, and scalability milestones required to evolve **DUMPS** from an MVP portfolio demonstration into an enterprise-ready, multi-tenant photo distribution platform.

---

## 📋 Comprehensive Production Checklist

### 1. 👤 Authentication & Multi-Tenant Authorization (AuthN & AuthZ)
> **Goal:** Eliminate data leakage (IDOR risks), secure private photos, and provide users with a stateful album history dashboard.

- [ ] **Hybrid Guest / OAuth Architecture:**
  - [ ] Implement short-lived, anonymous guest session tokens so recruiters and one-time visitors can test the app with zero sign-up friction.
  - [ ] Integrate OAuth2 / JWT authentication (e.g., Google Sign-In via Supabase Auth, Clerk, or Auth0) for registered users.
- [ ] **Multi-Tenant Data Isolation:**
  - [ ] Replace the hardcoded `DEFAULT_USER_ID = "user_v1_placeholder"` in `config.py` with the authenticated subject ID (`user_id`).
  - [ ] Scope all MongoDB queries (`uploads`, `jobs`, `clusters`) strictly by `user_id`.
  - [ ] Prefix all Cloudflare R2 storage keys with the user's namespace: `/{user_id}/{upload_id}/{photo_filename}`.
- [ ] **Stateful User Dashboard:**
  - [ ] Build a frontend dashboard to view past photo dumps, revisit previous face clusters, and monitor long-running background jobs across multiple devices.

---

### 2. ⚡ Asynchronous Task Queue & Concurrency Management
> **Goal:** Prevent server crashes (OOM on 512MB RAM limits) when multiple users initiate photo clustering jobs at the same time.

- [ ] **Decoupled Message Broker:**
  - [ ] Introduce a lightweight message queue (**Redis + Celery**, **ARQ**, or **BullMQ**) to separate HTTP file ingestion from ML inference.
  - [ ] Change `POST /api/jobs/{upload_id}/start` to push a task ticket to the Redis queue and immediately return HTTP 202 Accepted.
- [ ] **Job Serialization for Constrained Hardware:**
  - [ ] Configure the task worker to process jobs sequentially (concurrency = 1) on free/low-tier instances to strictly honor the 512MB RAM ceiling.
- [ ] **Dedicated GPU Worker (High-Throughput Scaling):**
  - [ ] Package the ML face pipeline into a dedicated GPU container using InsightFace with `CUDAExecutionProvider` for sub-second inference on large batches (500+ photos).

---

### 3. 📦 True HTTP Chunked Streaming for Zip Generation
> **Goal:** Eliminate in-memory buffering so that creating large zip downloads (hundreds of megabytes) never spikes server RAM.

- [ ] **Streaming Zip Generator:**
  - [ ] Replace the in-memory `io.BytesIO()` buffer in `zip_service.py` with an asynchronous generator (e.g., using `zipstream-ng` or Python's native streaming).
- [ ] **Backpressure & Direct Egress:**
  - [ ] Stream bytes directly from Cloudflare R2 into FastAPI's `StreamingResponse` so photos are compressed and piped to the user's browser in small 64KB chunks.
  - [ ] Keep server memory footprint under 5MB during multi-gigabyte zip downloads.

---

### 4. ⏱️ Automated 24-Hour Lifecycle Purge (Privacy & Cost Control)
> **Goal:** Programmatically enforce the 24-hour privacy promise and prevent unbounded storage accumulation in Cloudflare R2 and MongoDB Atlas.

- [ ] **Database Level (MongoDB TTL Indexing):**
  - [ ] Create native MongoDB Time-To-Live (TTL) indexes on `created_at` fields across all collections:
    ```python
    await db.uploads.create_index("created_at", expireAfterSeconds=86400)
    await db.jobs.create_index("created_at", expireAfterSeconds=86400)
    await db.clusters.create_index("created_at", expireAfterSeconds=86400)
    ```
- [ ] **Object Storage Level (Cloudflare R2 Lifecycle Rules):**
  - [ ] Configure a Cloudflare R2 Bucket Lifecycle Rule to automatically expire and delete all objects older than 1 day (86,400 seconds).
- [ ] **Orphan File Reconciliation Worker:**
  - [ ] Implement a nightly scheduled maintenance task that compares R2 object prefixes against active MongoDB upload documents and cleans up orphaned files.

---

### 5. 🛡️ Strict Input Validation, Anti-Malware & Rate Limiting
> **Goal:** Guard the backend against disguised executables, polyglot payloads, and Denial of Service (DoS) attacks.

- [ ] **File Signature Verification (Magic Bytes):**
  - [ ] Validate image file signatures using `python-magic` or Pillow header inspection instead of trusting client-supplied file extensions (`.jpg`, `.png`, `.heic`).
- [ ] **Upload Bounds & Quotas:**
  - [ ] Enforce strict maximum file size bounds (e.g., max 25 MB per individual image; max 500 MB per batch upload).
  - [ ] Reject non-image MIME types at the HTTP gateway level before saving to disk or object storage.
- [ ] **API Rate Limiting:**
  - [ ] Integrate `slowapi` or Cloudflare WAF rate limiting on `POST /api/uploads` (e.g., maximum 5 uploads per hour per IP address) to prevent automated abuse.
- [ ] **Corrupt Media Quarantine:**
  - [ ] Safely isolate corrupt, truncated, or unreadable image files without terminating the background clustering pipeline.

---

### 6. 🔄 Crash Recovery, Fault Tolerance & Observability
> **Goal:** Ensure the system gracefully handles unexpected container restarts, network partitions, and unhandled errors.

- [ ] **Job State Reconciliation on Boot:**
  - [ ] On FastAPI startup (`lifespan`), run a reconciliation query to identify any jobs stuck in `"processing"` due to a container crash and mark them `"failed"` with an actionable user message: *"Server restarted during processing. Please retry."*
- [ ] **Worker Heartbeats & Timeouts:**
  - [ ] Add a `last_heartbeat` timestamp to `JobDocument` updated every 5 seconds by the processing loop to identify zombie jobs.
- [ ] **Centralized Observability:**
  - [ ] Integrate **Sentry** for real-time error tracking and alerting.
  - [ ] Add **Prometheus / OpenTelemetry** metrics to track inference latency, face detection counts, and R2 transfer speeds.

---

## 🎯 Interview Cheat-Sheet: How to Speak to These Trade-offs

When discussing **DUMPS** in engineering interviews, highlight the design rationale behind the current MVP and your vision for the production target:

| Architectural Area | Current MVP Implementation | Production Target (Next Steps) | Engineering Rationale / Soundbite |
|---|---|---|---|
| **Multi-Tenancy** | Single-tenant (`DEFAULT_USER_ID`) | Google OAuth2 + JWT + Scoped R2 folders | *"Prioritized frictionless recruiter testing for the MVP, while designing clean namespace prefixes for seamless multi-tenant migration."* |
| **Worker Architecture** | In-process `asyncio.create_task` | Decoupled **Redis + Celery** worker queue | *"To avoid multi-tenant memory contention on free 512MB RAM cloud tiers, we serialize clustering jobs through a message broker."* |
| **Zip Delivery** | In-memory `io.BytesIO` buffer | Chunked HTTP `StreamingResponse` | *"Eliminates memory spikes by piping compressed chunks directly from cloud object storage to the client download stream without intermediate buffering."* |
| **Data Retention** | Manual deletion | Dual Cloudflare R2 lifecycle rules + MongoDB TTL | *"Prevents orphaned binary accumulation in cloud storage while programmatically backing our privacy-first promise."* |
| **Edge Resilience** | Single-thread CPU ONNX session | Dedicated GPU workers with queue backpressure | *"Engineered aggressive memory and model pruning for low-cost CPU hosting, with a modular pipeline ready for GPU offloading."* |
