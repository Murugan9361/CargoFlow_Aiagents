FROM node:24.22.0-alpine
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY index.html tsconfig.json vite.config.ts eslint.config.js ./
COPY src ./src
COPY --from=shared flow /shared/flow
ARG USE_MOCKS=true
ARG FRONTEND_GATEWAY_URL=http://localhost:8000
ARG USE_LIBRARY_PICTURES=false
RUN npm run build
CMD ["npm", "run", "preview", "--", "--host", "0.0.0.0"]
