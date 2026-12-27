package cn.recon;

import jakarta.servlet.DispatcherType;
import java.util.EnumSet;
import org.eclipse.jetty.ee11.servlet.ServletContextHandler;
import org.eclipse.jetty.server.LocalConnector;
import org.eclipse.jetty.server.Server;

/**
 * Developer-only container smoke tests for rejected requests, without a listener or an upstream.
 * This class never enters ops.war.
 */
public final class ServletCheck {
    private static String exchange(LocalConnector connector, String method, String path,
                                   String headers, int expected) throws Exception {
        String response = connector.getResponse(method + " /ops/" + path + " HTTP/1.1\r\n" +
            "Host: localhost\r\nConnection: close\r\nContent-Length: 0\r\n" + headers + "\r\n");
        if (!response.startsWith("HTTP/1.1 " + expected + " ") || !response.contains("Cache-Control: no-store"))
            throw new AssertionError(method + " " + path + " status/header mismatch");
        return response;
    }
    public static void main(String[] args) throws Exception {
        var server = new Server();
        var connector = new LocalConnector(server);
        server.addConnector(connector);
        var context = new ServletContextHandler(ServletContextHandler.SESSIONS);
        context.setContextPath("/ops");
        context.addServlet(Gateway.class, "/gateway/*");
        context.addServlet(Gateway.class, "/healthz");
        context.addFilter(Headers.class, "/*", EnumSet.of(DispatcherType.REQUEST));
        server.setHandler(context);
        server.start();
        try {
            exchange(connector, "GET", "healthz", "", 200);
            exchange(connector, "GET", "gateway/reports/17/download", "X-Identity: admin\r\n", 401);
            exchange(connector, "GET", "gateway/me", "Authorization: Bearer invalid\r\n", 401);
            exchange(connector, "POST", "gateway/sessions", "", 403);
            exchange(connector, "GET", "gateway/metrics", "", 404);
            String csrf = exchange(connector, "GET", "gateway/csrf", "", 204);
            if (!csrf.contains("X-CSRF-Token: ") || !csrf.contains("Set-Cookie: ")) throw new AssertionError();
            String cookie = csrf.split("Set-Cookie: ")[1].split(";")[0];
            String nonce = csrf.split("X-CSRF-Token: ")[1].split("\r")[0];
            String headers = "Cookie: " + cookie + "\r\nX-CSRF-Token: " + nonce + "\r\n";
            exchange(connector, "POST", "gateway/receipts", headers, 401);
            exchange(connector, "POST", "gateway/sessions", headers, 415);
            exchange(connector, "DELETE", "gateway/sessions/current", "Cookie: " + cookie + "\r\n", 403);
            System.out.println("Servlet container checks passed (local connector, no listener)");
        } finally {
            server.stop();
        }
    }
}
