package com.orangecode.tianmu.agentbridge;

/** Disposable credentials stand in for the website identity service only. */
public final class BusinessAuthentication {
    public record Principal(String tenantId, String userId) {}
    private final String owner, other;

    public BusinessAuthentication(String owner, String other) {
        this.owner = "Bearer " + owner;
        this.other = "Bearer " + other;
    }

    public Principal authenticate(String auth) {
        if (owner.equals(auth)) return new Principal("one", "43");
        if (other.equals(auth)) return new Principal("one", "88");
        throw new BridgeException("UNAUTHORIZED", 401);
    }
}
