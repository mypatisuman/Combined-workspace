FROM node:24-alpine

WORKDIR /workspace

RUN corepack enable

COPY package.json pnpm-workspace.yaml pnpm-lock.yaml ./
COPY common/contracts/package.json common/contracts/package.json
COPY web/package.json web/package.json

RUN pnpm install --frozen-lockfile

COPY common/contracts common/contracts
COPY web web

RUN pnpm --filter @combined-ws/web build

WORKDIR /workspace/web
EXPOSE 3000
CMD ["pnpm", "start"]
