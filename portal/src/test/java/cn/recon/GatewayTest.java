package cn.recon;

import java.io.ByteArrayInputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Set;
import com.google.gson.JsonParser;
import org.junit.Test;

public final class GatewayTest {
    private static void check(boolean condition) {
        if (!condition) throw new AssertionError();
    }

    @Test public void pathAllowlist() {
        check(Gateway.permitted("GET", "/batches/33/attempts"));
        check(Gateway.permitted("POST", "/candidates/5/approve"));
        check(Gateway.permitted("GET", "/reports/17/download"));
        for (String path: new String[] {"/metrics", "//etc/", "/../../../sessions", "/files/%2e", "/files/1?x", "/files/1\u0000", "/reports/7/approve"}) {
            check(!Gateway.permitted("GET", path));
            check(!Gateway.permitted("POST", path));
        }
        check(!Gateway.permitted("POST", "/me"));
        check(!Gateway.permitted("DELETE", "/reports/5"));
        check(!Gateway.permitted("GET", "/sessions"));
    }

    @Test public void safeSessionResponse() {
        var user = JsonParser.parseString("""
            {"username":"张三","grants":[{"role":"OPS","scope_id":"TEST01","token":"secret"}],"token":"secret","password":"secret"}
            """).getAsJsonObject();
        check(!Gateway.userView(user).toString().contains("secret"));
        check(Gateway.userView(user).has("grants"));
    }

    @Test public void validationAndLimits() throws Exception {
        check(!Gateway.csrfMatch(null, null));
        check(!Gateway.csrfMatch("mismatch", "match"));
        check(Gateway.csrfMatch("1".repeat(64), "1".repeat(64)));
        check(Gateway.readBounded(new ByteArrayInputStream("abc".getBytes(StandardCharsets.UTF_8)), 3).length == 3);
        try {
            Gateway.readBounded(new ByteArrayInputStream(new byte[4]), 3);
            throw new AssertionError();
        } catch (Gateway.LimitExceeded expected) { }
    }

    @Test public void operationMatrix() throws Exception {
        Path spec = Path.of("../contracts/operations.json");
        if (!Files.exists(spec)) spec = Path.of("contracts/operations.json");
        var operations = JsonParser.parseString(Files.readString(spec)).getAsJsonObject();
        check(!operations.isEmpty());
        for (var entry : operations.keySet()) {
            String route = entry.split(" ", 2)[1];
            String path = route.substring("/v1".length()).replace("{id}", "45");
            for (String method : Set.of("GET", "POST", "DELETE", "PUT", "TRACE")) {
                if (Gateway.permitted(method, path) != operations.has(method + " " + route)) {
                    throw new AssertionError(method + " " + route + " diverges from contract");
                }
            }
        }
    }

    public static void main(String[] args) throws Exception {
        var test = new GatewayTest();
        test.pathAllowlist();
        test.safeSessionResponse();
        test.operationMatrix();
        test.validationAndLimits();
    }
}
