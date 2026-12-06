# Container acceptance

These disposable images test root installation for a nonroot user without
sudo, zsh PATH discovery, tool verification, ownership, and a no-change rerun.
They do not configure services, credentials, private sources, or fleet hosts.

Run from the repository root:

```sh
docker build --target defaults --build-arg BASE_IMAGE=debian:12 -f tests/container/Dockerfile .
docker build --target defaults --build-arg BASE_IMAGE=ubuntu:22.04 -f tests/container/Dockerfile .
docker build --target defaults --build-arg BASE_IMAGE=ubuntu:24.04 -f tests/container/Dockerfile .
docker build --target optional-node -f tests/container/Dockerfile .
```

Network access to the documented public installer sources is required.
