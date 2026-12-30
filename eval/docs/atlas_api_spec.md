# Atlas Payments API v2 Specification

## 1. Authentication & Base URL
All Atlas API requests must be sent over HTTPS to `https://api.atlaspay.example/v2`. Authentication uses bearer tokens passed in the `Authorization` header (`Authorization: Bearer <api_key>`). API keys are scoped to either `sandbox` or `live` environments and must be rotated every 180 days.

## 2. Rate Limits
Standard merchant accounts are limited to 120 requests per minute per API key. Enterprise accounts receive 600 requests per minute. When a client exceeds its quota, the API returns HTTP `429 Too Many Requests` along with a `Retry-After` header specifying the wait duration in seconds.

## 3. Idempotency
To prevent duplicate charges during network retries, `POST /charges` and `POST /refunds` accept an optional `Idempotency-Key` header (UUID v4 recommended). Idempotency keys are stored for 24 hours. Repeating a request with the same key and identical payload returns the original cached response.

## 4. Webhooks & Retry Policy
Atlas sends asynchronous webhook events (`charge.succeeded`, `charge.failed`, `refund.created`) signed with HMAC-SHA256 in the `X-Atlas-Signature` header. Endpoints must respond with a `2xx` status within 5 seconds. Failed deliveries are retried using exponential backoff up to 6 attempts over 24 hours before being marked `dead_letter`.

## 5. Settlement & Fees
Card transactions settle on a `T+2` business day schedule for domestic USD payments and `T+4` business days for cross-border currencies. Standard domestic processing fees are 2.9% + $0.30 per successful charge. Refunds return the principal amount to the customer, while the original processing fee is non-refundable.
