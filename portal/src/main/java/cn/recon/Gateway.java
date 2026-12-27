package cn.recon;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.*;
import java.io.*;
import java.net.URI;
import java.net.http.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Duration;
import java.util.HexFormat;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;

/** A narrow server-side session bridge. Go authorizes each action and object. */
public final class Gateway extends HttpServlet {
    private static final Pattern READ = Pattern.compile(
        "/(me|dashboard|deliveries|pending-inputs|files(/[1-9][0-9]*)?|batches(/[1-9][0-9]*(/attempts)?)?|" +
        "candidates/[1-9][0-9]*(/(differences|totals))?|reports(/[1-9][0-9]*/(download|totals))?|cases(/[1-9][0-9]*/events)?|" +
        "assignments|receipts|alerts(/[1-9][0-9]*/events)?|audit|config-versions|replay-requests|withdrawals|requests/[a-zA-Z0-9-]{1,100})");
    private static final Pattern WRITE = Pattern.compile(
        "/(sessions|uploads|replay-previews|replay-requests|replay-requests/[1-9][0-9]*/approve|" +
        "batches/[1-9][0-9]*/cancel|candidates/[1-9][0-9]*/(approve|reject)|reports/[1-9][0-9]*/withdrawals|" +
        "withdrawals/[1-9][0-9]*/approve|cases/[1-9][0-9]*/events|receipts|alerts/[1-9][0-9]*/(ack|resolve)|" +
        "config-versions|config-versions/[1-9][0-9]*/approve)");
    private static final Pattern ID = Pattern.compile("[a-zA-Z0-9_-]{8,100}");
    private static final SecureRandom RANDOM = new SecureRandom();
    private static final int MIB = 1 << 20;
    private static final HttpClient CLIENT = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(4))
        .version(HttpClient.Version.HTTP_1_1).followRedirects(HttpClient.Redirect.NEVER).build();
    private String api;

    public void init() throws ServletException {
        api = System.getenv().getOrDefault("RECON_API", "http://api:8080");
        if (!api.matches("https?://[a-zA-Z0-9.-]+(:[0-9]{1,5})?")) {
            throw new ServletException("Invalid RECON_API");
        }
    }

    static boolean permitted(String method, String path) {
        if (path == null) return false;
        return switch (method) {
            case "GET" -> READ.matcher(path).matches();
            case "POST" -> WRITE.matcher(path).matches();
            case "DELETE" -> "/sessions/current".equals(path);
            default -> false;
        };
    }
    static boolean csrfMatch(String stored, String sent) {
        return stored != null && sent != null && sent.length() == 64 &&
            MessageDigest.isEqual(stored.getBytes(StandardCharsets.UTF_8), sent.getBytes(StandardCharsets.UTF_8));
    }
    static JsonObject userView(JsonObject data) {
        var view = new JsonObject();
        for (String key : Set.of("username", "request_id")) {
            if (data.has(key)) view.addProperty(key, data.get(key).getAsString());
        }
        var grants = new JsonArray();
        for (var item : data.getAsJsonArray("grants")) {
            var grant = item.getAsJsonObject();
            var visible = new JsonObject();
            visible.addProperty("scope_id", grant.get("scope_id").getAsString());
            visible.addProperty("role", grant.get("role").getAsString());
            grants.add(visible);
        }
        view.add("grants", grants);
        return view;
    }
    static final class LimitExceeded extends IOException {}
    static byte[] readBounded(InputStream input, int max) throws IOException {
        byte[] body = input.readNBytes(max + 1);
        if (body.length > max) throw new LimitExceeded();
        return body;
    }

    private static String nonce(HttpSession session, boolean rotate) {
        synchronized (session) {
            String value = (String) session.getAttribute("csrf");
            if (rotate || value == null) {
                byte[] bytes = new byte[32];
                RANDOM.nextBytes(bytes);
                value = HexFormat.of().formatHex(bytes);
                session.setAttribute("csrf", value);
            }
            return value;
        }
    }

    private static void fail(HttpServletResponse res, int status, String code, String requestId) throws IOException {
        if (res.isCommitted()) return;
        res.resetBuffer();
        res.setStatus(status);
        res.setContentType("application/json;charset=UTF-8");
        var body = new JsonObject();
        body.addProperty("code", code);
        body.addProperty("request_id", requestId);
        res.getOutputStream().write(body.toString().getBytes(StandardCharsets.UTF_8));
    }

    private boolean backendReady() {
        var probe = HttpRequest.newBuilder(URI.create(api + "/readyz")).timeout(Duration.ofSeconds(3)).GET().build();
        try {
            return CLIENT.send(probe, HttpResponse.BodyHandlers.discarding()).statusCode() == 200;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return false;
        } catch (IOException e) {
            // Connection refusal and a timed-out probe both mean unavailable.
            return false;
        }
    }

    @Override protected void service(HttpServletRequest req, HttpServletResponse res) throws IOException {
        String id = req.getHeader("X-Request-ID");
        if (id == null || !ID.matcher(id).matches()) id = UUID.randomUUID().toString();
        res.setHeader("X-Request-ID", id);
        res.setContentType("application/json;charset=UTF-8");
        try {
            if ("GET".equals(req.getMethod()) && "/healthz".equals(req.getServletPath())) {
                res.getWriter().write("{\"status\":\"ok\"}");
                return;
            }
            if ("GET".equals(req.getMethod()) && "/readyz".equals(req.getServletPath())) {
                res.setStatus(backendReady() ? 200 : 503);
                return;
            }
            forward(req, res, id);
        } catch (LimitExceeded e) {
            fail(res, 413, "PAYLOAD_LIMIT", id);
        } catch (HttpTimeoutException e) {
            fail(res, 504, "UPSTREAM_TIMEOUT", id);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            fail(res, 503, "REQUEST_INTERRUPTED", id);
        } catch (IllegalStateException e) {
            fail(res, 401, "SESSION_INVALIDATED", id);
        } catch (IOException | RuntimeException e) {
            if (res.isCommitted()) throw new IOException("Interrupted response " + id);
            fail(res, 502, "UPSTREAM_UNAVAILABLE", id);
        } finally {
            if ("DELETE".equals(req.getMethod()) && "/sessions/current".equals(req.getPathInfo()) &&
                req.getAttribute("logout") != null) {
                var previous = req.getSession(false);
                if (previous != null) {
                    try { previous.invalidate(); } catch (IllegalStateException ignored) {
                        // A concurrent request already invalidated this session.
                    }
                }
            }
        }
    }

    private void forward(HttpServletRequest req, HttpServletResponse res, String id)
            throws IOException, InterruptedException {
        String method = req.getMethod();
        String path = req.getPathInfo();
        boolean get = "GET".equals(method);
        if (get && "/csrf".equals(path)) {
            res.setHeader("X-CSRF-Token", nonce(req.getSession(true), false));
            res.setStatus(204);
            return;
        }
        if (!permitted(method, path)) {
            fail(res, 404, "ROUTE_NOT_FOUND", id);
            return;
        }
        var session = req.getSession(false);
        if (!get && (session == null || !csrfMatch((String)session.getAttribute("csrf"), req.getHeader("X-CSRF-Token")))) {
            fail(res, 403, "CSRF_INVALID", id);
            return;
        }

        boolean login = "/sessions".equals(path);
        boolean upload = "/uploads".equals(path);
        boolean download = path.endsWith("/download");
        String token = session == null ? null : (String) session.getAttribute("apiToken");
        if (!login && token == null) {
            fail(res, 401, "SESSION_REQUIRED", id);
            return;
        }
        if (login && token != null) {
            fail(res, 409, "LOGOUT_REQUIRED", id);
            return;
        }
        String query = req.getQueryString();
        if (query != null && ((!get && !upload) || query.length() > 2048 ||
                !query.matches("[a-zA-Z0-9~.%_=&+-]+"))) {
            fail(res, 400, "BAD_QUERY", id);
            return;
        }
        var builder = HttpRequest.newBuilder(URI.create(api + "/v1" + path + (query == null ? "" : "?" + query)))
            .header("X-Request-ID", id)
            .timeout(Duration.ofSeconds(upload || download ? 600 : 25));
        if (!login) builder.header("Authorization", "Bearer " + token);
        if (!get && !login) {
            String key = req.getHeader("Idempotency-Key");
            if (key == null || !ID.matcher(key).matches()) {
                fail(res, 400, "BAD_KEY", id);
                return;
            }
            builder.header("Idempotency-Key", key);
        }
        if (upload) {
            long length = req.getContentLengthLong();
            int limit = "manifest.json".equals(req.getParameter("name")) ? MIB : 256 * MIB;
            if (length > limit) throw new LimitExceeded();
            if (length <= 0 || !"application/octet-stream".equals(req.getContentType())) {
                fail(res, 400, "BAD_UPLOAD", id);
                return;
            }
            InputStream source = req.getInputStream();
            var stream = HttpRequest.BodyPublishers.ofInputStream(() -> source);
            builder.header("Content-Type", "application/octet-stream")
                .POST(HttpRequest.BodyPublishers.fromPublisher(stream, length));
        } else if ("POST".equals(method)) {
            if (req.getContentType() == null || !req.getContentType().split(";",2)[0].equalsIgnoreCase("application/json")) {
                fail(res, 415, "JSON_REQUIRED", id);
                return;
            }
            byte[] body = readBounded(req.getInputStream(), login ? 4096 : MIB);
            builder.header("Content-Type", "application/json").POST(HttpRequest.BodyPublishers.ofByteArray(body));
        } else if ("DELETE".equals(method)) {
            req.setAttribute("logout", true);
            builder.DELETE();
        } else {
            builder.GET();
        }
        var upstream = CLIENT.send(builder.build(), HttpResponse.BodyHandlers.ofInputStream());
        int status = upstream.statusCode();
        try (InputStream stream = upstream.body()) {
            if (status >= 300 && status < 400) {
                fail(res, 502, "UNEXPECTED_REDIRECT", id);
                return;
            }
            res.setStatus(status);
            if (download && status == 200) {
                res.setContentType("application/zip");
                res.setHeader("Content-Disposition", "attachment; filename=\"report-" + path.split("/")[2] + ".zip\"");
                upstream.headers().firstValueAsLong("content-length").ifPresent(res::setContentLengthLong);
                stream.transferTo(res.getOutputStream());
                return;
            }
            if (status == 401 && !login) session.invalidate();
            if (status == 204) return;
            byte[] body = readBounded(stream, 8 * MIB);
            if (login || "/me".equals(path)) {
                if (status >= 400) {
                    fail(res, status, status == 429 ? "LOGIN_THROTTLED" : "IDENTITY_FAILED", id);
                    return;
                }
                var data = JsonParser.parseString(new String(body, StandardCharsets.UTF_8)).getAsJsonObject();
                var visible = userView(data);
                if (login) {
                    String newToken = data.get("token").getAsString();
                    if (newToken.isBlank()) {
                        fail(res, 502, "INVALID_SESSION_RESPONSE", id);
                        return;
                    }
                    req.changeSessionId();
                    session.setAttribute("apiToken", newToken);
                    res.setHeader("X-CSRF-Token", nonce(session, true));
                }
                body = visible.toString().getBytes(StandardCharsets.UTF_8);
            }
            res.getOutputStream().write(body);
        }
    }
}
