package com.tianmu.agent.feedback;

import com.tianmu.agent.core.FeedbackAnalysis.*;
import com.tianmu.agent.feedback.FeedbackCompression.*;
import com.tianmu.agent.feedback.FeedbackModels.*;
import java.util.*;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Zero-cost local keyword recall ensuring niche focus-matching units reach confirmation on large videos. */
final class FeedbackFocusRecall {
    private FeedbackFocusRecall() {}

    static final int MAX_RECALL = 14;
    private static final Pattern SPLIT_CONNECTORS = Pattern.compile("[\\s,，、;；:：/|+·]+|(?:和|与|及|或|的|了|在|对|于)");
    private static final Pattern CJK_RUN = Pattern.compile("[\\p{IsHan}]{2,}");
    private static final Pattern ASCII_TERM = Pattern.compile("[a-zA-Z0-9][a-zA-Z0-9.+_-]{1,24}");
    private static final Set<String> STOPWORDS = Set.of(
            "报告", "观众", "评论", "弹幕", "留言", "专门", "大家", "帮我", "给我",
            "结合", "画面", "视频", "原片", "片子", "反馈", "整理", "梳理", "总结",
            "分析", "看看", "一下", "这个", "那个", "这里", "那里", "什么", "怎么",
            "如何", "哪些", "多少", "有没有", "是不是", "不要", "不用", "专题", "专项",
            "重点", "聚焦", "围绕", "针对", "关心", "想知道", "只想看", "部分", "地方"
    );

    static Material attachFocus(Material material, String reportFocus) {
        String focus = reportFocus == null ? "" : reportFocus.strip();
        if (focus.isBlank() || material.inputs().isEmpty()) return material;
        var updatedInputs = material.inputs().stream().map(input -> input.withReportFocus(focus)).toList();
        return new Material(material.version(), material.policy(), material.protocolRevision(), material.manifest(),
                material.rawCounts(), material.eligibleCounts(), material.excluded(), material.exactExpressions(),
                material.clusters(), updatedInputs, material.representativeCount(), material.modelBytes(),
                material.unclassified(), material.unclassifiedExamples(), material.bucketMetric(),
                material.stats(), material.keywords());
    }

    static Material augment(Material material, List<SourceMaterial> parts, String reportFocus,
                            FeedbackCompression compression, FeedbackObjects objects) {
        String focus = reportFocus == null ? "" : reportFocus.strip();
        if (focus.isBlank() || material.inputs().isEmpty() || parts == null || parts.isEmpty()) {
            return attachFocus(material, focus);
        }
        List<String> terms = extractTerms(focus);
        if (terms.isEmpty()) {
            return attachFocus(material, focus);
        }

        var existingClusterByMember = new HashMap<String, String>();
        var clusterMembers = new LinkedHashMap<String, List<String>>();
        var clusterReps = new LinkedHashMap<String, List<Representative>>();
        for (var cluster : material.clusters()) {
            clusterMembers.put(cluster.id(), new ArrayList<>(cluster.members()));
            clusterReps.put(cluster.id(), new ArrayList<>(cluster.representatives()));
            for (var memberId : cluster.members()) {
                existingClusterByMember.putIfAbsent(memberId, cluster.id());
            }
        }
        clusterMembers.computeIfAbsent(FeedbackCompression.INDEPENDENT_GROUP, k -> new ArrayList<>());
        clusterReps.computeIfAbsent(FeedbackCompression.INDEPENDENT_GROUP, k -> new ArrayList<>());

        var coveredIds = new HashSet<String>();
        for (var input : material.inputs()) {
            for (var group : input.groups()) {
                coveredIds.add(group.id());
                coveredIds.addAll(group.originalIds());
                group.replies().forEach(r -> coveredIds.add(r.id()));
            }
        }

        String lowerFocus = focus.toLowerCase(Locale.ROOT);
        record ScoredUnit(Unit unit, int matches, boolean exactPhrase) {}
        var scored = new ArrayList<ScoredUnit>();
        for (var part : parts) {
            for (var unit : part.eligible()) {
                if (unit.author() || coveredIds.contains(unit.id()) || FeedbackTextQuality.lowInformation(unit.text())) {
                    continue;
                }
                String hay = (unit.text() + "\n" + Objects.toString(unit.replyContext(), "")).toLowerCase(Locale.ROOT);
                int hits = 0;
                for (String term : terms) {
                    if (hay.contains(term)) hits++;
                }
                if (hits > 0) {
                    boolean exact = !lowerFocus.isBlank() && hay.contains(lowerFocus);
                    scored.add(new ScoredUnit(unit, hits, exact));
                }
            }
        }
        if (scored.isEmpty()) {
            return attachFocus(material, focus);
        }

        Comparator<Unit> byLikes = Comparator.comparing(Unit::likeCount, Comparator.nullsLast(Comparator.reverseOrder()))
                .thenComparing(Unit::id);
        scored.sort(Comparator.comparingInt(ScoredUnit::matches).reversed()
                .thenComparing(Comparator.comparing(ScoredUnit::exactPhrase).reversed())
                .thenComparing(ScoredUnit::unit, byLikes));

        var recalledGroups = new ArrayList<Group>();
        var movedFromUnclassified = new HashSet<String>();
        String snapshotHash = material.manifest() == null ? "" : Objects.toString(material.manifest().sha256(), "");

        for (int i = 0; i < Math.min(MAX_RECALL, scored.size()); i++) {
            Unit u = scored.get(i).unit();
            Representative rep = compression.representativeFor(u, 1L, snapshotHash);
            String targetCluster = existingClusterByMember.get(u.id());
            if (targetCluster == null) {
                targetCluster = FeedbackCompression.INDEPENDENT_GROUP;
                clusterMembers.get(targetCluster).add(u.id());
                existingClusterByMember.put(u.id(), targetCluster);
                movedFromUnclassified.add(u.id());
            }
            boolean repAlreadyPresent = clusterReps.get(targetCluster).stream().anyMatch(r -> r.id().equals(rep.id()));
            if (!repAlreadyPresent) {
                clusterReps.get(targetCluster).add(rep);
            }
            recalledGroups.add(new Group(u.id(), u.source(), rep.text(), rep.context(), u.author(),
                    rep.playbackMs(), 1L, List.of(u.id()), targetCluster, rep.likes()));
        }

        var updatedInputs = new ArrayList<Input>(material.inputs().size());
        for (int i = 0; i < material.inputs().size(); i++) {
            Input in = material.inputs().get(i);
            if (i == 0) {
                var combinedGroups = new ArrayList<Group>(in.groups().size() + recalledGroups.size());
                combinedGroups.addAll(in.groups());
                combinedGroups.addAll(recalledGroups);
                updatedInputs.add(new Input(in.kind(), combinedGroups, in.children(), in.video(),
                        in.correction(), in.knownTopics(), in.rerankDegraded(), focus));
            } else {
                updatedInputs.add(in.withReportFocus(focus));
            }
        }

        var updatedClusters = new ArrayList<Cluster>(clusterMembers.size());
        for (var entry : clusterMembers.entrySet()) {
            String cid = entry.getKey();
            List<String> members = entry.getValue();
            List<Representative> reps = clusterReps.get(cid);
            if (FeedbackCompression.INDEPENDENT_GROUP.equals(cid) && members.isEmpty() && reps.isEmpty()) {
                continue;
            }
            updatedClusters.add(new Cluster(cid, members, reps));
        }

        var allGroups = updatedInputs.stream().flatMap(in -> in.groups().stream()).toList();
        int modelBytes = objects.bytes(allGroups.stream().map(FeedbackRerankConfirmation::modelEvidence).toList());
        var remainingUnclassified = material.unclassified().stream()
                .filter(id -> !movedFromUnclassified.contains(id)).toList();
        var remainingExamples = material.unclassifiedExamples().stream()
                .filter(r -> !movedFromUnclassified.contains(r.id())).toList();

        return new Material(material.version(), material.policy(), material.protocolRevision(), material.manifest(),
                material.rawCounts(), material.eligibleCounts(), material.excluded(), material.exactExpressions(),
                updatedClusters, updatedInputs, allGroups.size(), modelBytes,
                remainingUnclassified, remainingExamples, material.bucketMetric(),
                material.stats(), material.keywords());
    }

    static List<String> extractTerms(String reportFocus) {
        if (reportFocus == null || reportFocus.isBlank()) return List.of();
        var result = new LinkedHashSet<String>();
        for (String token : SPLIT_CONNECTORS.split(reportFocus.strip())) {
            String clean = token.strip();
            if (clean.length() < 2 || STOPWORDS.contains(clean)) continue;
            Matcher ascii = ASCII_TERM.matcher(clean.toLowerCase(Locale.ROOT));
            while (ascii.find()) {
                result.add(ascii.group());
            }
            Matcher cjk = CJK_RUN.matcher(clean);
            while (cjk.find()) {
                String run = cjk.group();
                if (!STOPWORDS.contains(run)) {
                    result.add(run);
                }
                if (run.length() > 2) {
                    for (int i = 0; i <= run.length() - 2; i++) {
                        String bg = run.substring(i, i + 2);
                        if (!STOPWORDS.contains(bg)) result.add(bg);
                    }
                }
            }
        }
        return List.copyOf(result);
    }
}
