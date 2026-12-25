package com.orangecode.tianmu.interceptor;

import com.orangecode.tianmu.agentbridge.ContentProcessingController;
import com.orangecode.tianmu.application.CurrentUser;
import com.orangecode.tianmu.utils.JwtUtil;
import org.junit.jupiter.api.*;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.method.HandlerMethod;
import java.util.Base64;
import java.util.List;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class JWTInterceptorTest {
    private String original;
    private JWTInterceptor interceptor;
    private ValueOperations<String, String> values;

    @BeforeEach void setup() {
        original = System.getProperty("tianmu.jwt.secret-base64");
        byte[] key = new byte[32]; new java.security.SecureRandom().nextBytes(key);
        System.setProperty("tianmu.jwt.secret-base64", Base64.getEncoder().encodeToString(key));
        var redis = mock(StringRedisTemplate.class); values = mock(ValueOperations.class);
        when(redis.opsForValue()).thenReturn(values);
        interceptor = new JWTInterceptor(); ReflectionTestUtils.setField(interceptor, "sessionAuthentication",
                new com.orangecode.tianmu.application.SessionAuthentication(redis));
    }

    @AfterEach void restore() {
        if (original == null) System.clearProperty("tianmu.jwt.secret-base64");
        else System.setProperty("tianmu.jwt.secret-base64", original);
    }

    @Test void verifiedTokenBindsIdentityWithBothSupportedHeaderFormats() throws Exception {
        String token = JwtUtil.generate("1"); when(values.get("1")).thenReturn(token);
        for (String header : new String[]{token, "Bearer " + token}) {
            var request = request(header); var response = new MockHttpServletResponse();
            assertTrue(interceptor.preHandle(request, response, new Object()));
            assertEquals(1L, new CurrentUser(request).requireUserId());
        }
    }

    @Test void revokedSessionRejectsRequestAndClearsStaleIdentity() throws Exception {
        var request = request(JwtUtil.generate("1")); request.setAttribute(CurrentUser.ATTRIBUTE, 2L);
        var response = new MockHttpServletResponse();
        assertFalse(interceptor.preHandle(request, response, new Object()));
        assertEquals(401, response.getStatus()); assertNull(request.getAttribute(CurrentUser.ATTRIBUTE));
    }

    @Test void malformedOrOverflowingSubjectsCannotBecomeIdentity() throws Exception {
        for (String subject : new String[]{"wrong", "0", "9999999999999999999"}) {
            var request = request(JwtUtil.generate(subject));
            var response = new MockHttpServletResponse();
            assertFalse(interceptor.preHandle(request, response, new Object()));
            assertEquals(401, response.getStatus()); assertNull(request.getAttribute(CurrentUser.ATTRIBUTE));
        }
    }

    @Test void publicEndpointDoesNotAcquireUnverifiedIdentity() throws Exception {
        var request = request("invalid"); request.setRequestURI("/api/video/list");
        request.setAttribute(CurrentUser.ATTRIBUTE, 2L);
        assertTrue(interceptor.preHandle(request, new MockHttpServletResponse(), new Object()));
        assertNull(request.getAttribute(CurrentUser.ATTRIBUTE)); verifyNoInteractions(values);
    }

    @Test void onlyExactVectorServiceEndpointsSkipUserSession() throws Exception {
        for(String path:List.of("/api/internal/agent/vector-work/claim", "/api/internal/agent/vector-work/snapshot", "/api/internal/agent/vector-work/complete")){
            var request=request("");request.setRequestURI(path);request.setAttribute(CurrentUser.ATTRIBUTE,2L);
            assertTrue(interceptor.preHandle(request,new MockHttpServletResponse(),new Object()));assertNull(request.getAttribute(CurrentUser.ATTRIBUTE));
        }
        var request=request("");request.setRequestURI("/api/internal/agent/vector-work/other");
        assertFalse(interceptor.preHandle(request,new MockHttpServletResponse(),new Object()));
    }
    @Test void onlyExactPostContentServiceRoutesSkipUserSession() throws Exception {
        for(String path:List.of("/api/internal/agent/content-processing/grants","/api/internal/agent/content-processing/check",
                "/api/internal/agent/content-processing/media","/api/internal/agent/notes-processing/check","/api/internal/agent/notes-processing/grants")) {
            var request=new MockHttpServletRequest("POST",path);request.setAttribute(CurrentUser.ATTRIBUTE,2L);
            assertTrue(interceptor.preHandle(request,new MockHttpServletResponse(),new Object()));
            assertNull(request.getAttribute(CurrentUser.ATTRIBUTE));
            assertFalse(interceptor.preHandle(new MockHttpServletRequest("GET",path),new MockHttpServletResponse(),new Object()));
        }
        assertFalse(interceptor.preHandle(new MockHttpServletRequest("POST","/api/internal/agent/notes-processing/other"),new MockHttpServletResponse(),new Object()));
    }

    @Test void onlyExactGrantRevocationReachesTheServiceTokenControllerWithoutUserAuthentication() throws Exception {
        var controller = mock(ContentProcessingController.class);
        var handler = new HandlerMethod(controller, "revoke", String.class, java.util.UUID.class);
        String prefix = "/api/internal/agent/content-processing/grants/";
        String route = prefix + java.util.UUID.randomUUID() + "/revoke";
        var request = new MockHttpServletRequest("POST", route);
        request.setAttribute(CurrentUser.ATTRIBUTE, 43L);
        assertTrue(interceptor.preHandle(request, new MockHttpServletResponse(), handler));
        assertNull(request.getAttribute(CurrentUser.ATTRIBUTE));
        assertFalse(interceptor.preHandle(request, new MockHttpServletResponse(), new Object()));
        for (String method : List.of("GET", "PUT", "DELETE")) {
            var other = new MockHttpServletRequest(method, route);
            assertFalse(interceptor.preHandle(other, new MockHttpServletResponse(), handler));
        }
        for (String path : List.of(prefix + "not-a-uuid/revoke", prefix + "1-2-3-4-5/revoke",
                route + "/", route + "/other", route.replace("/revoke", "/issue"))) {
            var other = new MockHttpServletRequest("POST", path);
            assertFalse(interceptor.preHandle(other, new MockHttpServletResponse(), handler));
        }
        verifyNoInteractions(values);
    }

    @Test void missingOrInvalidTokenCannotPopulateIdentity() throws Exception {
        for (String header : new String[]{"", "invalid"}) {
            var request = request(header); var response = new MockHttpServletResponse();
            assertFalse(interceptor.preHandle(request, response, new Object()));
            assertEquals(401, response.getStatus()); assertNull(request.getAttribute(CurrentUser.ATTRIBUTE));
        }
        verifyNoInteractions(values);
    }

    @Test void replacedOnlineTokenRevokesThePreviousLogin() throws Exception {
        when(values.get("1")).thenReturn("replacement-session-token");
        var request = request(JwtUtil.generate("1")); var response = new MockHttpServletResponse();
        assertFalse(interceptor.preHandle(request, response, new Object()));
        assertEquals(401, response.getStatus()); assertNull(request.getAttribute(CurrentUser.ATTRIBUTE));
    }

    @Test void creatorAndHistoryEndpointsRequireAuthenticatedSession() throws Exception {
        for(String path:List.of("/api/creator/videos","/api/creator/videos/11","/api/creator/videos/11/status",
                "/api/creator/feedback","/api/creator/feedback/COMMENT/11","/api/history","/api/history/11")) {
            var request=request(""); request.setRequestURI(path);
            var response=new MockHttpServletResponse();
            assertFalse(interceptor.preHandle(request,response,new Object()));
            assertEquals(401,response.getStatus());
        }
    }

    @Test void publicBulletWindowAllowsGuests() throws Exception {
        var request = new MockHttpServletRequest("GET", "/api/video/bullets/window");
        assertTrue(interceptor.preHandle(request, new MockHttpServletResponse(), new Object()));
        verifyNoInteractions(values);
    }

    private MockHttpServletRequest request(String header) {
        var request = new MockHttpServletRequest("POST", "/api/video/like");
        request.addHeader("Authorization", header); return request;
    }
}
