// CloudFront Function (viewer-request), attached to EVERY behavior of the
// Tamlil distribution (default/site, /api/*, /audio/*). Gates the whole
// origin group behind per-user HTTP Basic Auth, and additionally enforces
// audio isolation on /audio/* so each user can only fetch their own
// recordings — nothing is reachable unauthenticated or cross-user, even
// before the request reaches S3 or the Lambda Function URL.
//
// __USERS_JSON__ is a placeholder substituted at `cdk synth`/deploy time
// (see lib/app-stack.ts) with a JSON object mapping the full
// `"Basic <base64(user:pass)>"` header value to the plain username, built
// from a gitignored users file (one `username:password` per line). The
// real credentials are never written to this file in git — only the
// placeholder is committed.
//
// CloudFront Functions run in a restricted JS runtime (roughly ES5.1 +
// some ES6): no require/module/fetch/console.log side effects that
// persist, no async. Keep this file dependency-free and simple.
function handler(event) {
    var request = event.request;
    var headers = request.headers;
    var USERS = __USERS_JSON__;

    var authHeader = headers.authorization;
    var user = authHeader ? USERS[authHeader.value] : undefined;
    if (!user) {
        return {
            statusCode: 401,
            statusDescription: "Unauthorized",
            headers: {
                "www-authenticate": { value: 'Basic realm="Tamlil"' },
            },
        };
    }

    // Basic Auth is validated here at the edge, so the origin does not need the
    // Authorization header. Remove it: the /api origin forwards viewer headers
    // to the Lambda Function URL, and a forwarded Basic "Authorization" collides
    // with the SigV4 "Authorization" that Origin Access Control sets when signing
    // to the origin — breaking the signature and making the origin return 403.
    delete request.headers.authorization;

    // Unconditionally SET (overwrite, never merge) x-tamlil-user to the
    // identity we just authenticated at the edge. The backend trusts this
    // header as the caller's identity — it must be impossible for a client
    // to smuggle a different value through, so any client-supplied
    // x-tamlil-user header is clobbered here regardless of what it was.
    request.headers["x-tamlil-user"] = { value: user };

    // Audio isolation: /audio/<user>/<rid>.m4a serves directly from the data
    // bucket via CloudFront, so this edge function is the only gate standing
    // between a request and another user's recordings. Enforce that the path
    // segment right after /audio/ matches the authenticated user.
    //
    // Defense-in-depth: reject when that segment is missing/empty too, not
    // just when it mismatches. `/audio/` or `/audio//x.m4a` yields a falsy
    // segment; a real username is always a clean, non-empty slug, so a
    // falsy segment can never be a legitimate request — 403 it explicitly
    // so it can never fall through to the origin.
    if (request.uri.indexOf("/audio/") === 0) {
        var audioUser = request.uri.split("/")[2];
        if (!audioUser || audioUser !== user) {
            return {
                statusCode: 403,
                statusDescription: "Forbidden",
            };
        }
    }

    return request;
}
