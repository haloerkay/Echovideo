package com.orangecode.tianmu.agentbridge;

/** Only this fixture's two randomly allocated tokens are recognized. */
public final class BusinessAuthentication {
    public record Principal(String tenantId, String userId) {}
    private final String owner;
    private final String outsider;

    public BusinessAuthentication(String owner, String outsider) {
        this.owner = "Bearer " + owner;
        this.outsider = "Bearer " + outsider;
    }

    public Principal authenticate(String header) {
        if (owner.equals(header)) return new Principal("fixture", "43");
        if (outsider.equals(header)) return new Principal("fixture", "44");
        throw new BridgeException("UNAUTHORIZED", 401);
    }
}
