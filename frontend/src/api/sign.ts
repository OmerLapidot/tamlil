// PUT/POST bodies sent to the /api/* CloudFront origin carry an
// `x-amz-content-sha256` header equal to the hex-encoded SHA-256 of the exact
// request body bytes. This was required when the Lambda Function URL origin
// was fronted by an Origin Access Control with SigV4 signing (SigningBehavior:
// always), where an unsigned payload made CloudFront's signature check fail
// with a 403. The stack now reaches the Function URL over a plain origin
// authenticated by the `x-origin-verify` secret header instead (see
// infra/lib/app-stack.ts), so the digest is no longer load-bearing — it is
// kept so that re-enabling OAC signing needs no frontend change.
// GET requests (empty body) are unaffected.
export async function bodySha256Hex(body: string): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(body))
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('')
}
