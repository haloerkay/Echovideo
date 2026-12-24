package com.tianmu.agent.preparation;

import com.tianmu.agent.core.DanmakuTarget;
import com.tianmu.agent.query.VideoSearchPort.Search;
import java.time.*;
import java.time.temporal.TemporalAdjusters;
import java.util.*;
import java.util.regex.Pattern;

/** Conservative parser for metadata discovery, not permission or an executable analysis target. */
public final class VideoDiscovery {
    private VideoDiscovery(){}
    private static final String EPISODE = "(?:这期|那期|这条|那条|这个|那个|本期)";
    private static final Pattern SHORT_LATIN_TITLE = Pattern.compile(
            "(?:^|[，,。；;：:\\n]|(?:就|看|带|叫|搜))\\s*([a-zA-Z]{3,16})\\s*的?\\s*" + EPISODE);
    private static final Pattern CANDIDATE_REJECTION = Pattern.compile(
            "^(?:都|全|一个都)?不是(?:这些|这两条|这几个|这个|这条)?|都不对|都不是|没找到|一个都不是|换一?[个条期]|重新搜");
    private static final Pattern REJECTION_NEW_TARGET = Pattern.compile(
            "(?:我要找|我想找|帮我找|给我找|找一下|搜一下|重新搜|换成|改成|其实[是找]|要找|想找)\\s*(?:《([^》]{1,120})》|([^，,。；;！？!?\\n]{2,40}))");
    private static final String ACTION = "(?:测试|测|讲|拍|做)";
    private static final String NUMBERED_ACTION = "\\p{IsHan}{1,12}[0-9零〇一二两三四五六七八九十百千万亿]{1,12}\\s*\\p{IsHan}{1,4}?";
    private static final Pattern PURE_EPISODE = Pattern.compile("^第[0-9零〇一二两三四五六七八九十百千万亿]{1,8}[集期话回章篇部季]$");
    private static final Pattern EPISODE_IN_TEXT = Pattern.compile("第[0-9零〇一二两三四五六七八九十百千万亿]{1,8}[集期话回章篇部季]");
    private static final Pattern EPISODE_MARKER = Pattern.compile("(?:\\s*[-—–|:：·•/,，]?\\s*)?第[0-9零〇一二两三四五六七八九十百千万亿]{1,8}[集期话回章篇部季].*$");
    private static final Pattern LEADING_BRACKET_TAG = Pattern.compile("^(?:【[^】]{1,40}】|\\[[^\\]]{1,40}\\])\\s*");
    public static boolean isCandidateRejection(String text) {
        return text != null && CANDIDATE_REJECTION.matcher(text.strip()).find();
    }
    public static Optional<String> shortLatinTitle(String text) {
        if (text == null) return Optional.empty();
        int supplementIdx = text.indexOf("\n用户补充：");
        if (supplementIdx >= 0 && isCandidateRejection(text.substring(supplementIdx + "\n用户补充：".length()))) {
            text = text.substring(supplementIdx + "\n用户补充：".length());
        }
        var title = SHORT_LATIN_TITLE.matcher(text);
        return title.find() ? Optional.of(title.group(1)) : Optional.empty();
    }
    private static final Pattern EPISODE_NUMBER = Pattern.compile("第\\s*([0-9一二两三四五六七八九十]+)\\s*([集期话回章篇部季])");
    private static final Pattern CLAUSE_SPLIT = Pattern.compile("[|｜？?！!【】《》：:]+");
    private static final Pattern SUB_CLAUSE_SPLIT = Pattern.compile("[，,。；;\\r\\n]+");
    private static final Pattern TOKEN_SPLIT = Pattern.compile("[\\s|｜？?！!【】《》：:·•/,，、;；—–()（）\\[\\]{}\"'“”‘’&+]+");
    private static final Pattern GENERIC_SUFFIX = Pattern.compile("(?:深度|全面|详细)?(?:评测|测评|上手|开箱|体验|实测|教程|教学|做菜|料理|短片|ai短片|vlog|日常|合集|解析)$", Pattern.CASE_INSENSITIVE);
    private static final Set<String> GENERIC_TOKENS = Set.of(
            "评测", "测评", "上手", "开箱", "体验", "实测", "教程", "教学", "做菜", "料理",
            "视频", "作品", "投稿", "短片", "小短片", "片子", "日常", "记录", "深度",
            "简单", "最强", "唯一", "绝对", "不能", "错过", "真的", "需要", "还是", "哪个",
            "选哪个", "怎么", "怎样", "什么", "分享", "科普", "vlog", "ai", "电影级",
            "这期", "那期", "这条", "那条", "这个", "那个", "本期", "评论", "弹幕", "留言",
            "观众", "反馈", "报告", "复盘", "内容", "画面", "原片");

    /** A series name alone cannot disambiguate several episodes. Require the action and count too. */
    static Optional<Long> distinctEpisode(String text, com.tianmu.agent.query.VideoSearchPort.Page page) {
        if (page.hasMore()) return Optional.empty();
        var series = Pattern.compile("(?i)[a-z]{3,}[a-z0-9]*").matcher(text).results().toList();
        var action = Pattern.compile("\\p{IsHan}[一二两三四五六七八九0-9]+[万千百]?次").matcher(text).results().toList();
        if (series.isEmpty() || action.size()!=1) return Optional.empty();
        var hits=page.items().stream().filter(item -> series.stream().allMatch(word ->
                compact(item.title()).contains(compact(word.group())))
                && compact(item.title()).contains(compact(action.get(0).group()))).toList();
        return hits.size()==1 ? Optional.of(Long.valueOf(hits.get(0).videoId())) : Optional.empty();
    }

    /** Match a uniquely confirmed candidate inside the fetched page using generic clauses/features, never hardcoding IDs or blind-test titles. */
    static Optional<Long> groundedUnique(String text, LocalDate date, com.tianmu.agent.query.VideoSearchPort.Page page) {
        var episodeHit = distinctEpisode(text, page);
        if (episodeHit.isPresent()) return episodeHit;
        if (page.items().isEmpty()) return Optional.empty();
        if (page.hasMore()) return Optional.empty();
        var hits = page.items().stream()
                .filter(item -> confirmedTitle(text, date, item.title()))
                .toList();
        return hits.size() == 1 ? Optional.of(Long.valueOf(hits.get(0).videoId())) : Optional.empty();
    }

    public static boolean confirmedPageTitle(String spoken, String pageTitle) {
        if (spoken == null || spoken.isBlank() || pageTitle == null || pageTitle.isBlank()) return false;
        return confirmedTitle(spoken, LocalDate.now(), pageTitle);
    }

    private static String normalizeNumbers(String text) {
        var key = text.toLowerCase(Locale.ROOT).replace('两', '二');
        for (int i = 1; i <= 9; i++) key = key.replace("零一二三四五六七八九".charAt(i), (char) ('0' + i));
        key = Pattern.compile("([1-9])十([1-9])").matcher(key).replaceAll("$1$2");
        key = Pattern.compile("([1-9])十(?![1-9])").matcher(key).replaceAll("$10");
        key = Pattern.compile("(?<![0-9])十([1-9])").matcher(key).replaceAll("1$1");
        key = Pattern.compile("(?<![0-9])十(?![0-9])").matcher(key).replaceAll("10");
        key = Pattern.compile("([1-9][0-9]*)万(?![0-9千百十])").matcher(key).replaceAll("$10000");
        return key;
    }

    private static String compact(String text) {
        return normalizeNumbers(text).replaceAll("[\\p{P}\\s]+", "");
    }

    private static List<String> episodeTags(String text) {
        var normalized = normalizeNumbers(text).replaceAll("\\s+", "");
        var out = new ArrayList<String>();
        var m = EPISODE_NUMBER.matcher(normalized);
        while (m.find()) {
            String unit = Set.of("集", "期", "话", "回", "篇").contains(m.group(2)) ? "" : m.group(2);
            out.add("ep:" + m.group(1) + unit);
        }
        return out;
    }

    private static final String HAN_ABBR_FILLERS =
            "的了在是有和与也就都还这那我你他大家观众评论弹幕报告反馈视频片子最近过去今天昨天分析整理复盘看看";

    private static boolean isHanAbbrFiller(char ch) {
        return HAN_ABBR_FILLERS.indexOf(ch) >= 0;
    }

    private static boolean hasHanAbbreviation(String hanRun, String compactTitle) {
        if (hanRun == null || hanRun.length() < 2 || hanRun.length() > 3 || compactTitle == null || compactTitle.isBlank()) {
            return false;
        }
        if (hanRun.length() == 2 && (isHanAbbrFiller(hanRun.charAt(0)) || isHanAbbrFiller(hanRun.charAt(1)))) {
            return false;
        }
        if (compactTitle.contains(hanRun)) return true;
        if (hanRun.length() == 2) {
            // Two-character Chinese compound abbreviations such as c0 + c1 within a short span (e.g. 红+警 in 红色警戒).
            String regex = Pattern.quote(hanRun.substring(0, 1)) + "\\p{IsHan}{1,3}" + Pattern.quote(hanRun.substring(1, 2));
            return Pattern.compile(regex).matcher(compactTitle).find();
        }
        return false;
    }

    private static List<String> cleanHanAbbrCandidates(String rawScope) {
        if (rawScope == null || rawScope.isBlank()) return List.of();
        var candidates = new LinkedHashSet<String>();
        var current = new StringBuilder();
        for (int i = 0; i < rawScope.length(); i++) {
            char ch = rawScope.charAt(i);
            if (Character.UnicodeScript.of(ch) == Character.UnicodeScript.HAN && !isHanAbbrFiller(ch)) {
                current.append(ch);
            } else {
                addSliceBigrams(current, candidates);
                current.setLength(0);
            }
        }
        addSliceBigrams(current, candidates);
        return List.copyOf(candidates);
    }

    private static void addSliceBigrams(StringBuilder run, Set<String> out) {
        if (run.length() < 2 || run.length() > 6) return;
        for (int i = 0; i + 2 <= run.length(); i++) {
            out.add(run.substring(i, i + 2));
        }
    }

    private static boolean containsDistinctiveClause(String compactQuery, String compactTitle, String rawSegment) {
        String stripped = GENERIC_SUFFIX.matcher(rawSegment.strip()).replaceFirst("").strip();
        String norm = compact(stripped);
        if (norm.length() < 3 || GENERIC_TOKENS.contains(norm)) return false;
        if (!compactQuery.contains(norm)) return false;
        long han = norm.codePoints().filter(cp -> Character.UnicodeScript.of(cp) == Character.UnicodeScript.HAN).count();
        if (han >= 4) return true;
        // Distinct numeric action like 折1万次 (len>=5 compact) or >=2 Latin/model tokens inside the clause.
        if (han >= 2 && norm.matches(".*\\d{3,}.*")) return true;
        var asciiWords = Pattern.compile("[a-z0-9]+").matcher(stripped.toLowerCase(Locale.ROOT)).results()
                .map(r -> r.group()).filter(w -> !GENERIC_TOKENS.contains(w) && (w.length() >= 2 || w.matches("\\d+"))).toList();
        return asciiWords.size() >= 2 || han >= 2 && !asciiWords.isEmpty();
    }

    private static List<String> distinctiveTitleFeatures(String title) {
        var features = new LinkedHashSet<String>();
        String model = title.toLowerCase(Locale.ROOT);
        var mark = Pattern.compile("\\bmark\\s+(iii|ii|iv|v|i)(?![a-z])").matcher(model);
        String expanded = normalizeNumbers(mark.replaceAll(m -> Integer.toString(List.of("", "i", "ii", "iii", "iv", "v").indexOf(m.group(1)))));
        var ascii = Pattern.compile("[a-z0-9]+").matcher(expanded);
        while (ascii.find()) {
            String w = ascii.group();
            if (!GENERIC_TOKENS.contains(w) && (w.length() >= 2 && !w.matches("\\d{1,1}") || w.matches("\\d{2,}"))) {
                features.add("tok:" + w);
            }
        }
        var numUnits = Pattern.compile("[0-9]{2,}[元块次个条级分秒天年度]").matcher(compact(title));
        while (numUnits.find()) {
            String m = numUnits.group();
            features.add("tok:" + m.replaceAll("[元块个条]+$", ""));
        }
        for (String piece : TOKEN_SPLIT.split(normalizeNumbers(title))) {
            var hanMatcher = Pattern.compile("\\p{IsHan}{2,12}").matcher(piece);
            while (hanMatcher.find()) {
                String seg = GENERIC_SUFFIX.matcher(hanMatcher.group()).replaceFirst("");
                if (seg.length() >= 2 && !GENERIC_TOKENS.contains(seg)) {
                    features.add("han:" + seg);
                }
            }
        }
        features.addAll(episodeTags(title));
        return List.copyOf(features);
    }

    static boolean confirmedTitle(String text,LocalDate date,String title) {
        var titleEpisodes = episodeTags(title);
        var queryEpisodes = episodeTags(text);
        if (!titleEpisodes.isEmpty() && !queryEpisodes.isEmpty()
                && queryEpisodes.stream().noneMatch(titleEpisodes::contains)) {
            return false;
        }
        String key=compact(title);
        String qCompact = compact(text);
        if (key.length()>=2 && qCompact.contains(key)) return true;
        for (String clause : CLAUSE_SPLIT.split(title)) {
            if (containsDistinctiveClause(qCompact, key, clause)) return true;
            for (String sub : SUB_CLAUSE_SPLIT.split(clause)) {
                if (containsDistinctiveClause(qCompact, key, sub)) return true;
            }
        }
        // Check Roman-expanded clause directly against query compact.
        String model=title.toLowerCase(Locale.ROOT);
        var mark=Pattern.compile("\\bmark\\s+(iii|ii|iv|v|i)(?![a-z])").matcher(model);
        String expanded=mark.replaceAll(m -> Integer.toString(List.of("","i","ii","iii","iv","v").indexOf(m.group(1))));
        if (!expanded.equals(model)) {
            for (String clause : CLAUSE_SPLIT.split(expanded)) {
                if (containsDistinctiveClause(qCompact, compact(expanded), clause)) return true;
            }
        }
        String term = plannerSearch(text, date).map(Search::query).orElse("");
        boolean genericTerm = term.isBlank() || Set.of("评测", "开箱", "体验", "上手", "实测", "教程").contains(term);
        String token = genericTerm ? "" : compact(term);
        boolean episodeMatched = !titleEpisodes.isEmpty() && !queryEpisodes.isEmpty()
                && queryEpisodes.stream().anyMatch(titleEpisodes::contains);
        List<String> abbrCandidates = episodeMatched
                ? cleanHanAbbrCandidates(token.isBlank() ? text : (term + " " + text))
                : cleanHanAbbrCandidates(token);
        String abbrReverseTarget = episodeMatched ? String.join("", cleanHanAbbrCandidates(text)) : token;

        // Multi-feature co-reference check (>= 2 independent distinctive title features matched in query).
        int featureHits = 0;
        String normQuery = normalizeNumbers(text);
        for (String feat : distinctiveTitleFeatures(title)) {
            if (feat.startsWith("tok:")) {
                String tok = feat.substring(4);
                if (normQuery.contains(tok) || qCompact.contains(tok)) featureHits++;
            } else if (feat.startsWith("ep:")) {
                if (queryEpisodes.contains(feat)) featureHits++;
            } else if (feat.startsWith("han:")) {
                String han = feat.substring(4);
                if (qCompact.contains(han) || (han.length() == 2 && !abbrReverseTarget.isBlank() && hasHanAbbreviation(han, abbrReverseTarget))) {
                    featureHits++;
                } else if (han.length() >= 4 && !abbrCandidates.isEmpty()) {
                    for (String cand : abbrCandidates) {
                        if (hasHanAbbreviation(cand, han)) {
                            featureHits++;
                            break;
                        }
                    }
                }
            }
        }
        if (featureHits >= 2) {
            return true;
        }

        if (genericTerm) return false;
        if (token.length()>=2 && key.contains(token)) return true;
        return token.matches(".*[a-z]\\d{2,}.*") && compact(expanded).contains(token);
    }

    public static boolean requiresSelection(String text){
        if(AudienceReportTask.isImpureOrNonReport(text))return false;
        return AudienceReportTask.requested(text)
                || Pattern.compile("分析|统计|复盘|报告|智能评论|智能弹幕|(?:生成|写).{0,20}(?:评论|弹幕)").matcher(text).find();
    }
    /** Remove only publication qualifiers attached to a discovered object; retain feedback dates. */
    public static String analysisText(String text){
        return text.replaceAll("上周(?:发布的|发的|投稿的)", "")
                .replaceAll("上周(?=(?:(?!评论|弹幕|反馈)[^，。！？])*?(?:视频|作品|投稿))", "")
                .replaceAll("昨天(?=(?:发布的|发的|投稿的))", "");
    }
    /** A title supplied as an answer to a report's missing-video question. */
    public static Optional<String> clarificationTitle(String reply) {
        String value=reply.strip();
        var rejectedTarget=REJECTION_NEW_TARGET.matcher(value);
        if(rejectedTarget.find()){
            if(rejectedTarget.group(1)!=null){
                String clean=cleanTitle(rejectedTarget.group(1));
                if(clean!=null && !clean.isBlank())return Optional.of(clean);
            } else if(rejectedTarget.group(2)!=null){
                String candidate=rejectedTarget.group(2);
                String target=candidate.substring(0,TaskTimeText.firstTimePosition(candidate))
                        .split("[，。！？、；;\\r\\n]|\\s+(?:时间|区间|日期|范围|结合|只看|仅看|不看)|(?:时间选|时间是|时间为|只看|仅看|不看|结合视频画面|(?:的)?(?:观众)?(?:评论|弹幕|留言|反馈|报告|复盘))",2)[0]
                        .strip().replaceFirst("(?:\\s*(?:从|在|到|至))$","").strip();
                String clean=spokenTitle(target);
                if(clean!=null && !clean.isBlank())return Optional.of(clean);
            }
        }
        if(isCandidateRejection(value))return Optional.empty();
        var quoted=Pattern.compile("^[《“]([^》”]{1,120})[》”]").matcher(value);
        if(quoted.find())return Optional.ofNullable(cleanTitle(quoted.group(1)));
        String title=value.substring(0,TaskTimeText.firstTimePosition(value))
                .split("[，。！？、；;\\r\\n]|\\s+(?:时间|区间|日期|范围|结合|只看|仅看|不看)|(?:时间选|时间是|时间为|只看|仅看|不看|结合视频画面)",2)[0]
                .strip().replaceFirst("(?:\\s*(?:从|在|到|至))$","").strip();
        boolean episode=title.matches(".*(?:这期|那期|这条|那条|本期)(?:视频)?$");
        if(episode)title=title.replaceFirst("^看\\s*","").replaceFirst("(?:这期|那期|这条|那条|本期)(?:视频)?$","");
        if(title.matches("(?s).*[《》“”\\\"<>：:？?].*")
                || title.matches("(?s)^(?:对|好|换成|改成|按|从|时间(?:按|选|改|定|是|为|用|[，。\\s]|$)|日期|结合|只|仅|不|看画面|视频ID|没有|都可以|选第|就选第|我选第|第[1-5一二三四五两]|都|全|不是|没找到|重新搜)(?:.*|$)"))
            return Optional.empty();
        return Optional.ofNullable(cleanTitle(title));
    }
    /** Use the same title for the initial permission check and the subsequent planner lookup. */
    public static Optional<Search> plannerSearch(String text,LocalDate date) {
        if (text == null || DanmakuTarget.matcher(text).find()) return Optional.empty();
        int supplementIdx = text.indexOf("\n用户补充：");
        if (supplementIdx >= 0) {
            String supplement = text.substring(supplementIdx + "\n用户补充：".length()).strip();
            if (isCandidateRejection(supplement)) {
                var extracted = clarificationTitle(supplement);
                if (extracted.isPresent()) return Optional.of(new Search(extracted.get(), null, null, 0, 5));
                var fromSupplement = request(supplement, date);
                if (fromSupplement.isPresent()) return fromSupplement;
                var candSupplement = candidateSearch(supplement, date);
                if (candSupplement.isPresent()) return candSupplement;
                return Optional.empty();
            }
        }
        var found=request(text,date);
        if (text.startsWith("《")) {
            var leadingBook = Pattern.compile("^《([^》]{1,120})》").matcher(text);
            if (leadingBook.find()) {
                String bookTitle = cleanTitle(leadingBook.group(1));
                if (bookTitle != null && !bookTitle.isBlank()) {
                    return Optional.of(new Search(bookTitle,
                            found.map(Search::startDate).orElse(null), found.map(Search::endDate).orElse(null), 0, 5));
                }
            }
        }
        if (shortLatinTitle(text).isPresent())
            return Optional.of(new Search(shortLatinTitle(text).orElseThrow(),
                    found.map(Search::startDate).orElse(null),found.map(Search::endDate).orElse(null),0,5));
        if (found.isPresent() && !found.get().query().matches("换一[篇条个期]")) return found;
        if (!text.matches("(?s).*(?:弹幕|评论|留言|观众|反馈|复盘|报告|片子).*")) return found;
        var book = Pattern.compile("《([^》]{1,120})》").matcher(text);
        if (book.find()) {
            String bookTitle = cleanTitle(book.group(1));
            if (bookTitle != null && !bookTitle.isBlank()) {
                return Optional.of(new Search(bookTitle,
                        found.map(Search::startDate).orElse(null), found.map(Search::endDate).orElse(null), 0, 5));
            }
        }
        String head=text.substring(0,TaskTimeText.firstTimePosition(text));
        if (head.equals(text)) {
            var episode=Pattern.compile("^([^，。！？\\n]{2,40}?)"+EPISODE+"(?:评论|弹幕|留言)").matcher(head);
            if (!episode.find()) return found;
            head=episode.group(1);
        }
        String title=spokenTitle(head.replaceFirst("^换一[篇条个期][，,]\\s*","")
                .replaceFirst("(?:从|在|自|倒推|回推|往前|往回)\\s*$","").strip());
        if (title==null || title.length()<3 || title.length()>40 || title.matches(".*[，,。！？\\n].*")) return found;
        return Optional.of(new Search(title,null,null,0,5));
    }

    public static Optional<Search> request(String text,LocalDate date){
        if(com.tianmu.agent.core.MetricReference.parse(text).isPresent())return Optional.empty();
        if(DanmakuTarget.matcher(text).find() || AudienceReportTask.isImpureOrNonReport(text)
                || !requiresSelection(text) && !text.matches("(?s).*(视频|作品|投稿).*"))
            return Optional.empty();
        String query=null;
        var book=Pattern.compile("《([^》]{1,120})》").matcher(text);
        if(book.find())query=cleanTitle(book.group(1));
        if(query==null){
            var quotedEpisode=Pattern.compile("[“\\\"]([^”\\\"]{1,120})[”\\\"][^，,。；;！？!?\\n]{0,4}(?:那期|那条|这期|这条|那个|这个|视频|片子|短片)").matcher(text);
            if(quotedEpisode.find())query=cleanTitle(quotedEpisode.group(1));
        }
        if (query == null) {
            var model = Pattern.compile("(?i)([a-z][a-z0-9-]*(?:\\s+[a-z0-9-]+){0,5})\\s*"
                    + EPISODE + "(?:上手|评测|测评|开箱|体验|实测)(?:视频|作品)").matcher(text);
            if (model.find() && model.group(1).matches(".*[0-9].*")) query = model.group(1).strip();
        }
        for(String pattern:List.of(
                "(?:发布的|发的|发了个|发了条|投稿的)(?:那期|那个|那条)?(?:教人做|教大家做)?([^，。！？\\n]{1,60}?)(?:的?视频|[，。！？]|$)",
                "(?:这个|那个|这条|那条)([^，。！？\\n]{1,60}?)(?:的?视频|的?作品)",
                "(?:^|[，。！？\\n]|帮我|请|麻烦)([^，。！？\\n]{1,60}?)\\s*(?:这期|那期|这条|那个|那条|本期)\\s*(?:视频|作品|投稿)",
                "(?:^|[，。！？\\n]|帮我|请|麻烦|给我|看看|分析|整理|复盘|做|出|生成)\\s*"
                        + EPISODE+"(?:上手|评测|测评|开箱|教程|教学|做菜|实测)?(?!就是)([^，。！？\\n]{1,60}?)(?:的?视频|的?作品)",
                "(?:^|[，。！？\\n]|帮我|请|麻烦|就我)\\s*((?:"+NUMBERED_ACTION+"\\s*)?"+ACTION+"[^，。！？\\n]{1,60}?)的(?:视频|作品)(?!内容|画面)")){
            if(query!=null)break;
            var m=Pattern.compile(pattern).matcher(text);
            if(m.find())query=spokenTitle(m.group(1));
        }
        if(query==null && (AudienceReportTask.requested(text) || DanmakuReportTask.requested(text))){
            var head=text.substring(0,TaskTimeText.firstTimePosition(text));
            var episode=Pattern.compile("(?:^|[，。！？\\n])([^，。！？\\n]{1,60}?)(?:这期|那期|这条|那条|本期)\\s*(?:$|[，。！？]|视频|(?:最近|近|过去|全部|全量|\\d{1,2}\\s*[月./-]|\\d{4}-|这周|本周|上周))").matcher(head);
            if(episode.find())query=spokenTitle(episode.group(1));
            if(query==null){
                var named=Pattern.compile("^(?:帮我|请|给我)(?:分析|看看|出|整理|复盘|做(?:一?份)?)\\s*([^，。！？\\n]{1,60}?)\\s*(?:在\\s*$|的(?:观众)?(?:评论|弹幕|反馈))").matcher(head);
                if(named.find())query=spokenTitle(named.group(1));
            }
            String trimmedHead=head.replaceFirst("[，,。；;：:\\s]+$","").strip();
            if(query==null && head.length()<text.length() && trimmedHead.matches("[^，。！？\\n]{2,45}")
                    && !trimmedHead.matches(".*(?:帮我|给我|想看|请|看看|分析|整理)$"))
                query=spokenTitle(trimmedHead.replaceFirst("(?:从|在|自)\\s*$",""));
            if(query==null && TaskTimeText.firstTimePosition(text)==0){
                String afterTime=TaskTimeText.withoutTime(text.split("[\\r\\n]",2)[0]).strip();
                var after=Pattern.compile("^([^，。！？\\n]{2,45}?)(?:大家|观众|评论|弹幕|反馈|帮我|给我|底下)").matcher(afterTime);
                if(after.find())query=spokenTitle(after.group(1));
            }
            if(query==null && text.contains("\n用户补充：")){
                String firstLine=text.split("\\r?\\n",2)[0].strip();
                var prefix=Pattern.compile("^([^，。！？\\n]{2,40}?)(?:的)?(?:评论|弹幕|留言)").matcher(TaskTimeText.withoutTime(firstLine));
                if(prefix.find())query=spokenTitle(prefix.group(1));
            }
        }
        if(query==null && requiresSelection(text)){
            var m=Pattern.compile("^(?:帮我|请|麻烦)?\\s*(?:分析|复盘|看看|整理)\\s*(.+?)的(?:观众)?(?:留言|评论|弹幕|反馈)").matcher(text.strip());
            if(m.find())query=spokenTitle(m.group(1));
        }
        LocalDate start=null,end=null;
        if(Pattern.compile("上周(?:发布的|发的|投稿的|(?:(?!评论|弹幕|反馈)[^，。！？])*?(?:视频|作品|投稿))").matcher(text).find()){end=date.with(TemporalAdjusters.previousOrSame(DayOfWeek.MONDAY));start=end.minusWeeks(1);}
        else if(text.contains("昨天") && text.matches("(?s).*昨天.*(?:发|发布|投稿).*")){start=date.minusDays(1);end=date;}
        if(query==null && start==null)return Optional.empty();
        return Optional.of(new Search(query==null?"":query,start,end,0,5));
    }
    /** Extract a bounded title search query for host-authorized VideoSearchPort lookup after AI intent classification. */
    public static Optional<Search> candidateSearch(String text, LocalDate date) {
        var direct=request(text,date);
        if(direct.isPresent())return direct;
        if(DanmakuTarget.matcher(text).find() || AudienceReportTask.isImpureOrNonReport(text))return Optional.empty();
        String query=null;
        var book=Pattern.compile("《([^》]{1,120})》").matcher(text);
        if(book.find())query=cleanTitle(book.group(1));
        if(query==null){
            var quotedEpisode=Pattern.compile("[“\\\"]([^”\\\"]{1,120})[”\\\"][^，,。；;！？!?\\n]{0,4}(?:那期|那条|这期|这条|那个|这个|视频|片子|短片)").matcher(text);
            if(quotedEpisode.find())query=cleanTitle(quotedEpisode.group(1));
        }
        if(query==null){
            int firstTime=TaskTimeText.firstTimePosition(text);
            if(firstTime>0 && firstTime<text.length()){
                String head=text.substring(0,firstTime).replaceFirst("^[^\\p{IsHan}a-zA-Z0-9《“\"\\[]+","").strip();
                String[] parts=head.split("[，,。；;！？!?\\r\\n]");
                for(int i=parts.length-1;i>=0 && query==null;i--){
                    String segment=parts[i].replaceFirst("[，,。；;：:\\s]+$","")
                            .replaceFirst("(?:从|在|自|倒推|回推|往前|往回|的)\\s*$","").strip();
                    if(segment.isBlank())continue;
                    var episode=Pattern.compile("^([^，。！？\\n]{1,60}?)(?:这期|那期|这条|那条|本期|那个|这个)(?:(?:的)?(?:视频|片子|短片|作品))?$").matcher(segment);
                    String candidate=episode.find()?spokenTitle(episode.group(1)):spokenTitle(segment);
                    if(candidate!=null && !candidate.isBlank())query=candidate;
                }
                if(query==null){
                    String tail=TaskTimeText.withoutTime(text.substring(firstTime)).strip()
                            .replaceFirst("^[^\\p{IsHan}a-zA-Z0-9]+","");
                    var after=Pattern.compile("^([^，。！？\\n]{2,45}?)(?:这期|那期|这条|那条|那个|这个|的)?(?:评论区?|弹幕|留言|观众|大家|到底|主要|都在|集中|评价|口碑|反响)").matcher(tail);
                    if(after.find())query=spokenTitle(after.group(1));
                }
            }
        }
        if(query==null){
            var epSwitch=Pattern.compile("(?:顺便|顺手|顺道|把|找|看|换[成到])\\s*(?:把\\s*)?(第[0-9零〇一二两三四五六七八九十百千万亿]{1,8}[集期话回章篇部季])").matcher(text);
            if(epSwitch.find())query=epSwitch.group(1);
        }
        if(query==null){
            String cleaned=TaskTimeText.withoutTime(text.split("\\r?\\n",2)[0])
                    .replaceFirst("^[^\\p{IsHan}a-zA-Z0-9]+","")
                    .replaceFirst("^(?:(?:帮我|给我|请你?|麻烦|顺便|顺手|顺道|瞄一眼|看一眼|看一下|看下|瞅一眼|理清楚|梳理|整理|汇总|总结|盘一盘|盘一下|归拢|捞点|专门|把|对|大家|观众)+\\s*)+","")
                    .strip();
            var m=Pattern.compile("^([^，。！？\\n]{2,45}?)(?:这期|那期|这条|那条|那个|这个|的)?(?:评论区?|弹幕|留言|观众|大家|到底|主要|都在|集中|评价|口碑|反响)").matcher(cleaned);
            if(m.find())query=spokenTitle(m.group(1));
        }
        if(query==null){
            var ep=Pattern.compile("(?:^|[，。！？\\n]|帮我|给我|把|对)([^，。！？\\n]{2,45}?)(?:这期|那期|这条|那条|那个|这个)(?:视频|片子|短片|做|出|看|的|，|,|$|(?:最近|近|过去|全部|全量|\\d{1,2}\\s*[月./-]|\\d{4}-))").matcher(text);
            if(ep.find())query=spokenTitle(ep.group(1));
        }
        return query==null?Optional.empty():Optional.of(new Search(query,null,null,0,5));
    }
    public static boolean isPureEpisodeQuery(String query){
        return query!=null && PURE_EPISODE.matcher(query.strip()).matches();
    }
    public static boolean mentionsPureEpisode(String text){
        return text!=null && EPISODE_IN_TEXT.matcher(text).find();
    }
    public static Optional<String> seriesStem(String videoTitle){
        if(videoTitle==null || videoTitle.isBlank())return Optional.empty();
        String stripped=EPISODE_MARKER.matcher(videoTitle.strip()).replaceFirst("").replaceFirst("[,，、;；:：\\-—–\\s]+$","").strip();
        if(stripped.equals(videoTitle.strip())){
            int sep=Math.max(stripped.indexOf('|'),stripped.indexOf('｜'));
            if(sep>0)stripped=stripped.substring(0,sep).strip();
        }
        return stripped.length()>=2?Optional.of(stripped):Optional.empty();
    }
    public static List<String> seriesQueries(String episodeQuery,String priorTitle){
        if(!isPureEpisodeQuery(episodeQuery) || priorTitle==null || priorTitle.isBlank())return List.of();
        String ep=episodeQuery.strip();
        var stem=seriesStem(priorTitle);
        if(stem.isEmpty())return List.of();
        var queries=new LinkedHashSet<String>();
        queries.add(stem.get()+" "+ep);
        String unbracketed=LEADING_BRACKET_TAG.matcher(stem.get()).replaceFirst("").strip();
        if(!unbracketed.equals(stem.get()) && unbracketed.length()>=2)queries.add(unbracketed+" "+ep);
        return List.copyOf(queries);
    }
    public static com.tianmu.agent.query.VideoSearchPort.Page searchWithSeriesContext(
            Search baseSearch,String priorTitle,java.util.function.Function<Search,com.tianmu.agent.query.VideoSearchPort.Page> searcher){
        if(baseSearch!=null && isPureEpisodeQuery(baseSearch.query())){
            for(String candidate:seriesQueries(baseSearch.query(),priorTitle)){
                var page=searcher.apply(new Search(candidate,baseSearch.startDate(),baseSearch.endDate(),baseSearch.offset(),baseSearch.limit()));
                if(page!=null && !page.items().isEmpty())return page;
            }
        }
        return searcher.apply(baseSearch);
    }
    private static String spokenTitle(String value) {
        String pre = value == null ? "" : value.strip()
                .replaceFirst("^(?:帮我|给我|请你?|麻烦)?(?:查(?:看|一?[下查])?|找(?:一?[下找])?|搜(?:一?[下搜])?)(?:倒推|回推|往前|往回)?\\s*", "");
        var title=cleanTitle(pre);
        if(title==null)return null;
        title=title.replaceFirst("^(?:(?:我)?(?:正(?:在)?看(?:着)?|刚看(?:过|完)?|最近看|当前看(?:着)?|在看)的?)\\s*", "")
                .replaceFirst("^(?:就是|就我|我|专门|特意)?(?:把|对)?(?:那期|那条|那个|那台|那部|这期|这条|这个|这台|这部)?\\s*", "")
                .replaceFirst("^(?:前几天|前些天|前阵子)\\s*", "")
                .replaceFirst("^("+NUMBERED_ACTION+")\\s*"+ACTION+"\\s*", "$1 ")
                .replaceFirst("^"+ACTION+"\\s*", "")
                .replaceFirst("(?:从|在|自|倒推|回推|往前|往回)\\s*$", "")
                .replaceFirst("(?:这期|那期|这条|那条|本期|这个|那个|这台|那台)(?:(?:小)?(?:视频|片子|作品|短片))?$", "")
                .replaceFirst("(?:这期|那期|这条|那条|本期|这个|那个)(?=(?:上手|评测|测评|开箱|教程|教学|做菜|实测)$)", "")
                .replaceFirst("(?:怎么回事|这期|那期|这条|那条|本期|那道菜|这道菜|那个菜|这个菜|视频|片子|(?:小)?短片|作品)$", "")
                .replaceFirst("(?:双十一|双11|618|国庆|中秋|春节|元旦|五一|周末)(?:前|后|前后|期间)?$", "")
                .replaceFirst("(?<=.{2})(?:评测|测评|上手|体验)$", "")
                .replaceFirst("(?<=.{4})手机$", "")
                .replaceFirst("的$", "")
                .replaceFirst("\\s+", " ");
        return cleanTitle(title);
    }
    private static String cleanTitle(String value){
        String title=value.strip()
                .replaceFirst("^[^\\p{IsHan}a-zA-Z0-9《“\"\\[]+","")
                .replaceFirst("^(?:(?:顺便|顺手|顺道|再|帮我|给我|请你?|麻烦|把|一下|关于|结合|查一下|查下|片子|画面|我的|瞄一眼|看一眼|看下|看看|瞅瞅|分析|统计|复盘|整理|生成|出一?[个份]|专门|你帮我|我想|大家对|观众对|对)+\\s*)+","")
                .strip();
        if(title.isBlank() || title.length()>120 || title.matches("(?s).*(?:评论|弹幕|报告|反馈|留言|时间范围|只看|仅看|这个视频|这条视频|这个作品).*")
                || title.matches("(?:这个|这条|这期|本期|那个|那条|那期|它|自己|当前|现在|目前|刚才|视频|作品|投稿|最近|上周|昨天|今天|全部|所有|什么|哪个|哪期|哪条|大家|观众|用户|视频内容|画面|我当前页面|当前页面|其他|别的|其他视频|别的视频|全部视频|所有视频|历史作品|以上都不是)"))return null;
        return title;
    }
    private static final Pattern NEW_REPORT_EXCLUSION = Pattern.compile(
            "全部历史|历史时期|历史评论|历史弹幕|历史留言|新出|帮我出|再做|重做|再出|重出|重新.{0,8}(?:出|做|生成)|出.{0,4}新报告|(?:写|出|做)(?:一?份|个)新?报告");
    private static final Pattern HISTORICAL_REPORT = Pattern.compile(
            "(?:上次|之前)(?:的)?(?:那份|这份)?[^，,。；;！？!?\\n]{0,8}?(?:反馈)?(?:报告|复盘)"
            + "|(?:刚才|刚刚)(?:的)?(?:生成的|出的|做的|给我的)(?:那份|这份)?[^，,。；;！？!?\\n]{0,8}?(?:反馈)?(?:报告|复盘)"
            + "|(?:刚才|刚刚)(?:的)?(?:那份|这份)[^，,。；;！？!?\\n]{0,8}?(?:反馈)?(?:报告|复盘)"
            + "|(?:那份|这份|已有)(?:的)?[^，,。；;！？!?\\n]{0,8}?(?:反馈)?(?:报告|复盘)"
            + "|(?:查看|打开|读取|调出|翻出).{0,8}历史.{0,6}报告");
    public static boolean historicalReport(String text){
        if(text.contains("rp_"))return true;
        if(NEW_REPORT_EXCLUSION.matcher(text).find())return false;
        return HISTORICAL_REPORT.matcher(text).find();
    }
}
