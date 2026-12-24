# Telegram Mini App chapter reader setup

The chapter reader is part of the bot repository and runs in the same Python process.

## Environment

Add these values to the bot's existing `.env` file:

```env
WEB_APP_URL=https://your-domain.example
WEB_APP_HOST=127.0.0.1
WEB_APP_PORT=8080
```

- `WEB_APP_URL` is the public HTTPS origin only; do not append `/reader`.
- Keep the reader HTTP listener bound to localhost.
- Point your existing HTTPS reverse proxy to `http://127.0.0.1:8080`.

## Nginx example

Inside the HTTPS server block for the same domain used in `WEB_APP_URL`:

```nginx
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

If the domain already serves another website, proxy only the reader paths instead:

```nginx
location /reader/ {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
}
location /api/reader/ {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

The bot validates Telegram Mini App `initData` on every reader API request. Session tokens are random, bound to the Telegram user ID, held in memory, and expire after two hours. Chapter image URLs are extracted on demand and cached only for the lifetime of that session. Direct reading does not call PDF credit deduction or PDF generation.

Restart the bot after adding the environment values. Without a public HTTPS `WEB_APP_URL`, PDF downloads continue to work and the reader buttons report that the web URL is not configured.
