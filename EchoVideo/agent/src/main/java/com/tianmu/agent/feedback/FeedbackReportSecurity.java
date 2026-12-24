package com.tianmu.agent.feedback;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.Base64;
import java.util.Objects;

/** The allowlist is derived from the shipped script, never from report data or stored HTML. */
public final class FeedbackReportSecurity {
    private FeedbackReportSecurity() {}

    static final String SCRIPT = resource("report.js");
    private static final String POLICY = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
            + "base-uri 'none'; form-action 'none'; script-src '" + scriptHash() + "'";

    // Intersect policies: the hash admits the fixed bytes, and this policy rules out external scripts with matching integrity.
    static final String INLINE_ONLY = "script-src 'unsafe-inline'";

    public static String responsePolicy() {
        return "sandbox allow-scripts; " + POLICY + "; frame-ancestors 'self', " + INLINE_ONLY;
    }

    static String documentPolicy() {
        return POLICY;
    }

    static String resource(String name) {
        try (var input = Objects.requireNonNull(FeedbackReportSecurity.class.getResourceAsStream("/feedback-report/" + name))) {
            // HTML parsers normalize source line endings before checking the script hash.
            return new String(input.readAllBytes(), StandardCharsets.UTF_8).replace("\r\n", "\n").replace('\r', '\n');
        } catch (IOException failed) {
            throw new UncheckedIOException(failed);
        }
    }

    private static String scriptHash() {
        try {
            var bytes = MessageDigest.getInstance("SHA-256").digest(SCRIPT.getBytes(StandardCharsets.UTF_8));
            return "sha256-" + Base64.getEncoder().encodeToString(bytes);
        } catch (NoSuchAlgorithmException impossible) {
            throw new IllegalStateException(impossible);
        }
    }
}
