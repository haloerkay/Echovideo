package com.tianmu.agent.evaluation.admission;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.evaluation.admission.EvaluationFeeLedger.Price;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.file.*;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.stream.Stream;

import static org.junit.jupiter.api.Assertions.*;

class EvaluationFeeLedgerResilienceTest {

    private static final Map<String, Price> PRICES = Map.of("chat:api.example.com:m", new Price(100, 200));

    @Test
    void transientMoveFailureRetriesAndLeavesNoTmpFiles(@TempDir Path dir) throws Exception {
        Path file = dir.resolve("ledger.json");
        var attempts = new AtomicInteger();
        EvaluationFeeLedger.FileMover flakyOnceTwice = (src, dst) -> {
            int n = attempts.incrementAndGet();
            if (n == 2 || n == 3) {
                throw new AccessDeniedException(src.toString(), dst.toString(), "antivirus lock");
            }
            Files.move(src, dst, StandardCopyOption.REPLACE_EXISTING);
        };
        try (var ledger = new EvaluationFeeLedger(file, 10_000, 9_000, PRICES, null, null, flakyOnceTwice)) {
            var res = ledger.admitChat("m", "api.example.com", 200, 100);
            assertNotNull(res);
            assertEquals(1, ledger.openReservations().size());
            var usage = new ObjectMapper().createObjectNode();
            usage.putObject("usage").put("prompt_tokens", 10).put("completion_tokens", 5);
            res.settle(usage);
            assertEquals(0, ledger.openReservations().size());
        }
        try (Stream<Path> walk = Files.list(dir)) {
            var remaining = walk.map(p -> p.getFileName().toString()).toList();
            assertFalse(remaining.stream().anyMatch(name -> name.contains(".tmp")), () -> "Temp leftover: " + remaining);
            assertTrue(remaining.contains("ledger.json"), () -> "Missing ledger: " + remaining);
        }
    }

    @Test
    void permanentMoveFailureRollsBackMemoryStateForAdmitBindSettleAndFail(@TempDir Path dir) throws Exception {
        Path file = dir.resolve("ledger.json");
        var blockMove = new java.util.concurrent.atomic.AtomicBoolean(false);
        EvaluationFeeLedger.FileMover controllable = (src, dst) -> {
            if (blockMove.get()) {
                throw new AccessDeniedException(src.toString(), dst.toString(), "locked permanently");
            }
            Files.move(src, dst, StandardCopyOption.REPLACE_EXISTING);
        };
        try (var ledger = new EvaluationFeeLedger(file, 10_000, 9_000, PRICES, null, null, controllable)) {
            blockMove.set(true);
            assertThrows(EvaluationFeeLedger.Corrupted.class, () -> ledger.admitChat("m", "api.example.com", 200, 100));
            assertEquals(0, ledger.openReservations().size());
            assertEquals(0L, ledger.conservativeUsedFen());

            blockMove.set(false);
            var res = ledger.admitChat("m", "api.example.com", 200, 100);
            long afterAdmitUsed = ledger.conservativeUsedFen();
            assertEquals(1, ledger.openReservations().size());

            blockMove.set(true);
            assertThrows(EvaluationFeeLedger.Corrupted.class, () -> res.bindRequestDigest(200L, "0".repeat(64)));
            assertTrue(ledger.openReservations().get(0).path("request_body_sha256").asText("").isBlank());

            var usage = new ObjectMapper().createObjectNode();
            usage.putObject("usage").put("prompt_tokens", 10).put("completion_tokens", 5);
            assertThrows(EvaluationFeeLedger.Corrupted.class, () -> res.settle(usage));
            assertEquals(1, ledger.openReservations().size());
            assertEquals(afterAdmitUsed, ledger.conservativeUsedFen());

            assertThrows(EvaluationFeeLedger.Corrupted.class, () -> res.fail("timeout"));
            assertEquals(1, ledger.openReservations().size());
            assertEquals(afterAdmitUsed, ledger.conservativeUsedFen());
            blockMove.set(false);
            res.settle(usage);
        }
        try (Stream<Path> walk = Files.list(dir)) {
            var remaining = walk.map(p -> p.getFileName().toString()).toList();
            assertFalse(remaining.stream().anyMatch(name -> name.contains(".tmp")), () -> "Temp leftover: " + remaining);
            assertTrue(remaining.contains("ledger.json"), () -> "Missing ledger: " + remaining);
        }
    }
}
