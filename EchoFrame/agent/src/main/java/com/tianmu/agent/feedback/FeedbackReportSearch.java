package com.tianmu.agent.feedback;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.core.FeedbackAnalysis.Source;
import com.tianmu.agent.core.FeedbackAnalysis.Unit;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.charset.Charset;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.function.Consumer;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.zip.Deflater;
import java.util.zip.GZIPOutputStream;

import static com.tianmu.agent.feedback.FeedbackReportJson.Original;

final class FeedbackReportSearch implements Consumer<Original> {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Charset GB18030 = Charset.forName("GB18030");
    private static final Pattern TAG_START = Pattern.compile("<(?=[!/?A-Za-z])");
    // The alphabet contains no JSON or HTML delimiters. Four bytes take five ASCII characters.
    private static final String BASE85 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz!#$%()*+,-.:;=?@[]^_{|}";
    private static final int FEATURED_PER_KIND = 32;
    private static final int WAVE_EXAMPLES = 6;
    private static final int MAX_LOW_INFO_PER_PEAK = 2;
    private static final Comparator<Candidate> LIKES = Comparator
            .<Candidate>comparingLong(c -> Objects.requireNonNullElse(c.row().likes(), 0L)).reversed()
            .thenComparingInt(Candidate::sequence);
    private static final Comparator<Candidate> PEAK_REP = Comparator
            .<Candidate>comparingLong(c -> Objects.requireNonNullElse(c.row().likes(), 0L)).reversed()
            .thenComparing(c -> c.row().playbackMs(), Comparator.nullsLast(Comparator.naturalOrder()))
            .thenComparingInt(Candidate::sequence);

    private record Candidate(Original row, String id, int sequence) {}
    private record PeakSample(String text, long playbackMs, int count) {}
    private record PeakGroup(String key, Candidate representative, int count, boolean lowInfo) {}
    private record Sample(List<Candidate> ordered, Set<Candidate> peakAnchors) {}
    private record Fit(int count, String payload) {}

    private final FeedbackReportJson report;
    private final List<Candidate> rows = new ArrayList<>();
    private final Map<String,FeedbackDiscussionMaterials.Activity> activity = new HashMap<>();
    private String packedFull;

    FeedbackReportSearch(FeedbackReportJson report) {
        this.report = report;
    }

    @Override public void accept(Original original) {
        rows.add(new Candidate(original, null, rows.size()));
    }

    void acceptUnit(Unit unit) {
        rows.add(new Candidate(original(unit), unit.id(), rows.size()));
        FeedbackDiscussionMaterials.countActivity(unit, activity, JSON);
    }

    static Original original(Unit unit) {
        return new Original(unit.text(), unit.source(), unit.playbackMs(), unit.likeCount(), unit.createdAt(), unit.authorNickname(), unit.reply());
    }

    String payload(int availableBytes, String packedStyle, boolean brief, boolean allowSample) {
        var data = new LinkedHashMap<String,Object>();
        var timeline = report.playback();
        var peaks = FeedbackReportTimeline.peaks(timeline);
        if(!brief){
            data.put("keywords", report.keywords());
            data.put("playback", timeline);
            data.put("timelinePeaks", peaks);
            var peakSamples = buildPeakSamples(timeline, peaks);
            if(!peakSamples.isEmpty()) data.put("peakSamples", peakSamples);
        }
        data.put("originalTotal", rows.size());
        if(packedStyle != null)data.put("packedStyle", packedStyle);
        if(rows.size() <= 1200) {
            data.put("originalSearchPool", completeOrder(brief).stream().map(c -> Row.from(c.row())).toList());
            String literal = fits(data, availableBytes);
            if(literal != null)return withFrames(literal, availableBytes);
            data.remove("originalSearchPool");
        }
        if(packedFull == null)packedFull = packRows(completeOrder(brief));
        data.put("packedOriginals", packedFull);
        String full = fits(data, availableBytes);
        if(full != null)return withFrames(full, availableBytes);
        if(!allowSample)return null;

        var sample = sample(timeline, peaks);
        var result = fitPrefix(data, sample.ordered(), availableBytes);
        if(result == null)return null;
        if(!new HashSet<>(sample.ordered().subList(0,result.count())).containsAll(sample.peakAnchors())){
            // Even a tight budget must leave a real example behind each visible playback peak.
            var waveFirst = new LinkedHashSet<>(sample.peakAnchors());
            waveFirst.addAll(sample.ordered());
            result = fitPrefix(data, List.copyOf(waveFirst), availableBytes);
        }
        return withFrames(result.payload(), availableBytes);
    }

    private List<Candidate> completeOrder(boolean brief) {
        return brief ? rows.stream().sorted(Comparator.comparing(c -> c.row().createdAt(),
                Comparator.nullsLast(Comparator.reverseOrder()))).toList() : rows;
    }

    private Sample sample(FeedbackPlaybackTrend timeline, List<Integer> peaks) {
        var byId = new HashMap<String,Candidate>();
        var repeats = new HashMap<String,Long>();
        var visible = new LinkedHashSet<Candidate>();
        var danmakuText = new HashMap<Candidate,String>();
        for(var candidate:rows){
            if(candidate.id() != null)byId.put(candidate.id(), candidate);
            if(candidate.row().source() == Source.DANMAKU){
                String key = FeedbackTextQuality.normalized(candidate.row().text()).toLowerCase(Locale.ROOT);
                danmakuText.put(candidate, key);
                repeats.merge(key, 1L, Long::sum);
            }
        }
        var knownThreads = new HashMap<Candidate,Double>();
        for(var topic:report.topics())for(var rep:topic.representatives()){
            var focus = byId.get(rep.id());
            if(focus == null)focus = rows.stream().filter(c -> matches(c.row(), rep)).findFirst().orElse(null);
            if(focus == null)continue;
            visible.add(focus);
            if(!rep.replies().isEmpty()){
                long max = rep.replies().stream().mapToLong(r -> Objects.requireNonNullElse(r.likes(), 0L)).max().orElse(0);
                knownThreads.put(focus, (double)max + rep.replies().size());
            }
        }

        Comparator<Candidate> repeated = Comparator.<Candidate>comparingLong(c -> repeats.get(danmakuText.get(c)))
                .reversed().thenComparing(LIKES);
        var waveAnchors = new LinkedHashSet<Candidate>();
        var waveExamples = new ArrayList<Candidate>();
        for(int peak:peaks){
            var examples=selectPeakGroups(timeline, peak).stream().map(PeakGroup::representative).toList();
            if(!examples.isEmpty()){
                waveAnchors.add(examples.get(0));
                waveExamples.addAll(examples.subList(1, examples.size()));
            }
        }
        visible.addAll(waveAnchors);
        visible.addAll(waveExamples);

        var roots = rows.stream().filter(c -> c.row().source()==Source.COMMENT && !c.row().reply()).toList();
        roots.stream().filter(c -> !visible.contains(c) && Objects.requireNonNullElse(c.row().likes(),0L)>0)
                .sorted(LIKES).limit(FEATURED_PER_KIND).forEach(visible::add);
        var threadScores = new HashMap<Candidate,Double>();
        for(var root:roots){
            var replies=root.id()==null?null:activity.get(root.id());
            double score=replies==null?knownThreads.getOrDefault(root,0.0):(double)replies.highestLike()+replies.replyCount();
            if(score>0)threadScores.put(root,score);
        }
        threadScores.keySet().stream().filter(c -> !visible.contains(c))
                .sorted(Comparator.<Candidate>comparingDouble(threadScores::get).reversed().thenComparing(LIKES))
                .limit(FEATURED_PER_KIND).forEach(visible::add);
        var seenText = new HashSet<String>();
        for(var candidate:visible)if(danmakuText.containsKey(candidate))seenText.add(danmakuText.get(candidate));
        danmakuText.keySet().stream().filter(c -> repeats.get(danmakuText.get(c))>1).sorted(repeated)
                .filter(c -> seenText.add(danmakuText.get(c))).limit(FEATURED_PER_KIND).forEach(visible::add);
        fillAcrossPeriods(visible, timeline);
        return new Sample(List.copyOf(visible), Collections.unmodifiableSet(waveAnchors));
    }

    private Map<String, List<PeakSample>> buildPeakSamples(FeedbackPlaybackTrend timeline, List<Integer> peaks) {
        if (timeline == null || peaks.isEmpty()) return Map.of();
        var result = new LinkedHashMap<String, List<PeakSample>>();
        for (int peak : peaks) {
            var groups = selectPeakGroups(timeline, peak);
            if (!groups.isEmpty()) {
                result.put(Integer.toString(peak), groups.stream()
                        .map(g -> new PeakSample(g.representative().row().text(), g.representative().row().playbackMs(), g.count()))
                        .toList());
            }
        }
        return result;
    }

    private List<PeakGroup> selectPeakGroups(FeedbackPlaybackTrend timeline, int peak) {
        if (timeline == null) return List.of();
        long start = timeline.binStart(peak), end = timeline.binEnd(peak);
        var grouped = new LinkedHashMap<String, List<Candidate>>();
        for (var candidate : rows) {
            var row = candidate.row();
            if (row.source() != Source.DANMAKU || row.playbackMs() == null
                    || row.playbackMs() < start || row.playbackMs() >= end) continue;
            String key = FeedbackTextQuality.normalized(row.text()).toLowerCase(Locale.ROOT);
            if (key.isEmpty()) continue;
            grouped.computeIfAbsent(key, k -> new ArrayList<>()).add(candidate);
        }
        if (grouped.isEmpty()) return List.of();
        var repeatedLowInfo = new ArrayList<PeakGroup>();
        var substantive = new ArrayList<PeakGroup>();
        var singleLowInfo = new ArrayList<PeakGroup>();
        for (var entry : grouped.entrySet()) {
            var list = entry.getValue();
            var rep = list.stream().min(PEAK_REP).orElseThrow();
            var group = new PeakGroup(entry.getKey(), rep, list.size(), lowInfoPeakText(rep.row().text()));
            if (!group.lowInfo()) substantive.add(group);
            else if (group.count() >= 2) repeatedLowInfo.add(group);
            else singleLowInfo.add(group);
        }
        Comparator<PeakGroup> byFreqAndRep = Comparator.<PeakGroup>comparingInt(PeakGroup::count).reversed()
                .thenComparing(PeakGroup::representative, PEAK_REP);
        repeatedLowInfo.sort(byFreqAndRep);
        substantive.sort(byFreqAndRep);
        singleLowInfo.sort(byFreqAndRep);

        var selected = new ArrayList<PeakGroup>(WAVE_EXAMPLES);
        int lowCap = Math.min(MAX_LOW_INFO_PER_PEAK, repeatedLowInfo.size());
        for (int i = 0; i < lowCap && selected.size() < WAVE_EXAMPLES; i++) {
            selected.add(repeatedLowInfo.get(i));
        }
        for (int i = 0; i < substantive.size() && selected.size() < WAVE_EXAMPLES; i++) {
            selected.add(substantive.get(i));
        }
        for (int i = lowCap; i < repeatedLowInfo.size() && selected.size() < WAVE_EXAMPLES; i++) {
            selected.add(repeatedLowInfo.get(i));
        }
        for (int i = 0; i < singleLowInfo.size() && selected.size() < WAVE_EXAMPLES; i++) {
            selected.add(singleLowInfo.get(i));
        }
        selected.sort(Comparator.<PeakGroup>comparingInt(PeakGroup::count).reversed()
                .thenComparing(PeakGroup::lowInfo)
                .thenComparing(PeakGroup::representative, PEAK_REP));
        return List.copyOf(selected);
    }

    private static boolean lowInfoPeakText(String text) {
        if (FeedbackTextQuality.lowInformation(text)) return true;
        if (FeedbackTextQuality.effectiveChars(text, 4) < 4) return true;
        String compact = FeedbackTextQuality.normalized(text)
                .replaceAll("\\[[^\\[\\]\\s]{1,30}\\]", "")
                .replaceAll("[\\p{P}\\p{Z}\\s]", "");
        return compact.length() >= 4 && compact.matches("^(.{1,2})\\1+$");
    }

    private static boolean matches(Original row, FeedbackCompression.Representative rep) {
        if(row.source()!=rep.source() || !Objects.equals(row.playbackMs(),rep.playbackMs())
                || rep.createdAt()!=null && !rep.createdAt().equals(row.createdAt()))return false;
        String text=FeedbackTextQuality.normalized(row.text());
        return rep.excerpt()?text.startsWith(rep.text()):text.equals(rep.text());
    }

    private void fillAcrossPeriods(Set<Candidate> chosen, FeedbackPlaybackTrend timeline) {
        long oldest=rows.stream().filter(c -> c.row().source()==Source.COMMENT && c.row().createdAt()!=null)
                .mapToLong(c -> c.row().createdAt().getEpochSecond()).min().orElse(0);
        long newest=rows.stream().filter(c -> c.row().source()==Source.COMMENT && c.row().createdAt()!=null)
                .mapToLong(c -> c.row().createdAt().getEpochSecond()).max().orElse(oldest);
        long days=Math.max(1, (newest-oldest)/24+1);
        long step=timeline==null?15000:Math.max(1,timeline.bucketMs());
        var strata=new TreeMap<Long,ArrayDeque<Candidate>>();
        for(var candidate:rows.stream().sorted(LIKES).toList()){
            if(chosen.contains(candidate))continue;
            var row=candidate.row();
            long key=row.source()==Source.COMMENT?
                    (row.createdAt()==null?-1:-2-(row.createdAt().getEpochSecond()-oldest)/days):
                    (row.playbackMs()==null?Long.MAX_VALUE:row.playbackMs()/step);
            strata.computeIfAbsent(key,k->new ArrayDeque<>()).add(candidate);
        }
        var queue=new ArrayDeque<>(strata.values());
        while(!queue.isEmpty()){
            var period=queue.removeFirst();
            chosen.add(period.removeFirst());
            if(!period.isEmpty())queue.addLast(period);
        }
    }

    private static Fit fitPrefix(Map<String,Object> data, List<Candidate> ordered, int availableBytes) {
        data.put("packedOriginals", packRows(List.of()));
        String minimum=fits(data,availableBytes);
        if(minimum==null)return null;
        var best=new Fit(0,minimum);
        int high=ordered.size();
        while(best.count()<high){
            int middle=best.count()+(high-best.count()+1)/2;
            data.put("packedOriginals",packRows(ordered.subList(0,middle)));
            String payload=fits(data,availableBytes);
            if(payload==null)high=middle-1;
            else best=new Fit(middle,payload);
        }
        return best;
    }

    private static String packRows(List<Candidate> candidates) {
        var tuples=candidates.stream().map(Candidate::row).map(r -> Arrays.asList(r.text(),r.source(),r.playbackMs(),r.likes(),
                r.createdAt()==null?null:r.createdAt().toString(),r.authorNickname(),r.reply())).toList();
        return pack(jsonForCompression(tuples),GB18030);
    }

    private static String fits(Map<String,Object> data, int availableBytes) {
        String payload=json(data);
        return utf8(payload)<=availableBytes?payload:null;
    }

    private String withFrames(String payload, int availableBytes) {
        if(report.videoDetails()!=null){
            var frames=report.videoDetails().peakFrames();
            for(int retained=frames.size();retained>0;retained--){
                String extra=",\"peakFrames\":"+json(frames.subList(0,retained));
                if(utf8(payload)+utf8(extra)<=availableBytes)return payload.substring(0,payload.length()-1)+extra+"}";
            }
        }
        return payload;
    }

    static String packStyle(String value) {
        return pack(value,StandardCharsets.UTF_8);
    }

    private static String pack(String value,Charset charset) {
        byte[] input=value.getBytes(charset);
        if(!value.equals(new String(input,charset)))throw new IllegalStateException("Could not encode report search data losslessly");
        var output=new ByteArrayOutputStream();
        try(var gzip=new GZIPOutputStream(output){{def.setLevel(Deflater.BEST_COMPRESSION);}}){
            gzip.write(input);
        }catch(IOException impossible){throw new UncheckedIOException(impossible);}
        byte[] bytes=output.toByteArray();
        int padding=(4-bytes.length%4)%4;
        var encoded=new StringBuilder(1+(bytes.length+padding)/4*5).append(padding);
        for(int offset=0;offset<bytes.length;offset+=4){
            long value32=0;
            for(int n=0;n<4;n++)value32=value32*256+(offset+n<bytes.length?Byte.toUnsignedInt(bytes[offset+n]):0);
            char[] group=new char[5];
            for(int n=4;n>=0;n--){group[n]=BASE85.charAt((int)(value32%85));value32/=85;}
            encoded.append(group);
        }
        return encoded.toString();
    }

    private static String jsonForCompression(Object value) {
        try {
            return JSON.writeValueAsString(value);
        } catch(JsonProcessingException failed){
            throw new IllegalStateException("Could not serialize report search data",failed);
        }
    }

    private static String json(Object value) {
        String json=TAG_START.matcher(jsonForCompression(value)).replaceAll(Matcher.quoteReplacement("\\u003c"));
        return json.replace("&","\\u0026").replace(">","\\u003e").replace("'","\\u0027")
                .replace("\u2028","\\u2028").replace("\u2029","\\u2029");
    }

    static int utf8(String value) {
        return value.getBytes(StandardCharsets.UTF_8).length;
    }

    private record Row(String text, Source source, Long playbackMs, Long likes, String createdAt,
                       @JsonInclude(JsonInclude.Include.NON_EMPTY) String authorNickname,
                       @JsonInclude(JsonInclude.Include.NON_DEFAULT) boolean reply) {
        static Row from(Original row) {
            return new Row(row.text(),row.source(),row.playbackMs(),row.likes(),
                    row.createdAt()==null?null:row.createdAt().toString(),row.authorNickname(),row.reply());
        }
    }
}
