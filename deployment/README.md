# Deployment assets

The Dockerfile runs the offline mock only. From the repository root:

```powershell
docker build -f deployment/Dockerfile -t personal-dev-agent:local .
docker run --rm --network none --read-only personal-dev-agent:local
```

No AWS infrastructure or paid deployment is defined or authorized. This is not a Telegram server. Verify Docker works before building. Image downloads use internet bandwidth. Pin a reviewed base-image digest before a hosted deployment.

The separate `worker/` Dockerfile implements T12's pinned, minimal execution image. Build it with `deployment/worker` as the context, not the repository root. The [isolated worker guide](../docs/isolated-worker.md) documents its build/run commands, enforced controls and real isolation tests. The original application smoke-test image above is not accepted as a worker image.
