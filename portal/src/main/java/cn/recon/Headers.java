package cn.recon;

import jakarta.servlet.*;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;

public final class Headers implements Filter {
    public void doFilter(ServletRequest request, ServletResponse response, FilterChain next)
            throws ServletException, IOException {
        var res = (HttpServletResponse) response;
        res.setHeader("Cache-Control", "no-store");
        res.setHeader("X-Content-Type-Options", "nosniff");
        res.setHeader("Referrer-Policy", "no-referrer");
        res.setHeader("Cross-Origin-Resource-Policy", "same-origin");
        res.setHeader("Content-Security-Policy", "default-src 'self'; base-uri 'none'; object-src 'none'; " +
                "frame-ancestors 'none'; form-action 'self'; img-src 'self'; style-src 'self'; script-src 'self'");
        next.doFilter(request, response);
    }
}
