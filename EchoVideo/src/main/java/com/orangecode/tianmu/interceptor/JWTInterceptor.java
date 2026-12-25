package com.orangecode.tianmu.interceptor;

import java.util.Arrays;
import java.util.List;
import java.util.regex.Pattern;

import com.orangecode.tianmu.agentbridge.ContentProcessingController;
import com.orangecode.tianmu.application.CurrentUser;
import com.orangecode.tianmu.application.SessionAuthentication;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;
import org.springframework.web.method.HandlerMethod;
import org.springframework.web.servlet.HandlerInterceptor;

@Component
public class JWTInterceptor implements HandlerInterceptor {

    private static final Pattern REVOKE_GRANT = Pattern.compile(
            "/api/internal/agent/content-processing/grants/[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}/revoke");

    @Autowired
    private SessionAuthentication sessionAuthentication;


    List<String> excludePaths = Arrays.asList(
            "/api/user/sendVerificationCode",
            "/api/user/register",
            "/api/user/info",
            "/api/user/loginCode",
            "/api/user/focus/list",
            "/api/user/fans/list",
            "/api/user/loginPassword",
            "/api/video/list",
            "/api/video/detail",
            "/api/video/bullets/window",
            "/api/video/comment/list",
            "/api/video/submit/list",
            "/api/video/coin/list",
            "/api/video/like/list",
            "/api/video/favorite/list",
            "/api/category",
            "/api/category/list",
            "/api/search/video",
            "/api/search/user"
    );

    @Override
    public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler) throws Exception {
        request.removeAttribute(CurrentUser.ATTRIBUTE);
        // 从请求头中获取token
        String token = request.getHeader("Authorization");

        // Public image URLs are restricted by MediaController to registered image files.
        if (request.getRequestURI().startsWith("/api/media/")) return true;

        // These private endpoints authenticate their dedicated service token in the controller.
        if (List.of("/api/internal/agent/vector-work/claim", "/api/internal/agent/vector-work/snapshot", "/api/internal/agent/vector-work/complete").contains(request.getRequestURI())) return true;
        if ("POST".equals(request.getMethod()) && List.of(
                "/api/internal/agent/content-processing/grants", "/api/internal/agent/content-processing/check",
                "/api/internal/agent/content-processing/media", "/api/internal/agent/notes-processing/check",
                "/api/internal/agent/notes-processing/grants").contains(request.getRequestURI())) return true;
        if ("POST".equals(request.getMethod()) && handler instanceof HandlerMethod method
                && method.getMethod().getDeclaringClass() == ContentProcessingController.class
                && method.getMethod().getName().equals("revoke")
                && REVOKE_GRANT.matcher(request.getRequestURI()).matches()) return true;

        if (excludePaths.contains(request.getRequestURI())) {
            return true;
        }

        // 身份只在签名与在线会话均验证成功后写入请求上下文。
        Long userId = sessionAuthentication.authenticate(token);
        if (userId != null) {
            request.setAttribute(CurrentUser.ATTRIBUTE, userId);
            return true;
        }

        return unauthorized(response);
    }

    private boolean unauthorized(HttpServletResponse response) throws java.io.IOException {
        response.setContentType("application/json;charset=UTF-8");
        response.setStatus(HttpServletResponse.SC_UNAUTHORIZED);
        response.getWriter().write("{\"code\": 401, \"message\": \"未授权的访问，请提供有效的Token\"}");

        return false;
    }
}
