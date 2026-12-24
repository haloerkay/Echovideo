package com.tianmu.agent.application;

import com.tianmu.agent.core.AgentTypes.ToolResult;
import com.tianmu.agent.core.AgentTypes.ModelContext;
import com.tianmu.agent.core.ModelInstructions;
import com.tianmu.agent.core.TaskTypes.Specification;
import com.tianmu.agent.query.VideoSearchPort.Candidate;
import java.time.LocalDate;
import java.util.*;
import java.util.regex.Pattern;

/** A discovery turn cannot complete an analysis while its target is still unresolved. */
public final class ResourceSelection {
    private static final ModelInstructions ACTIVATE_DISCOVERY = ModelInstructions.requireNamed("read_skill",
            "本轮先读取 resource-discovery Skill，以开放已有报告读取工具。");
    private static final ModelInstructions READ_REPORT = ModelInstructions.requireNamed("read_report",
            "已有报告链接已在当前问题或历史工具结果中给出，不要再搜索历史。提取该链接的 run_id 与 artifact_id，读取报告；回答选题与结论时读取 topics。");
    private static final ModelInstructions CLARIFY_REFERENCE = ModelInstructions.requireNamed("ask_clarification",
            "当前可读历史已检索结束，没有找到可验证的报告引用。请用户提供报告链接，不猜测报告编号。");
    private static final java.util.regex.Pattern REPORT_LINK = java.util.regex.Pattern.compile("/api/agent/runs/[0-9a-f-]{36}/reports/rp_[0-9a-f-]{36}");

    private ResourceSelection(){}
    private static final String CANDIDATE_HEADER="找到了多条视频，请选一条：";
    private static final String RECENT_HEADER="尚未找到可确定的目标视频。可以从以下作品里选：";
    private static final Pattern CANDIDATE_ROW=Pattern.compile("(?m)^([1-5])\\. (.+)（视频([1-9]\\d{0,18}) · (\\d{4}-\\d{2}-\\d{2})）$");
    private static final Pattern ORDINAL=Pattern.compile("^(?:我)?(?:选|就选|就要|就|要)?第\\s*([1-5一二三四五两])\\s*(?:个|条|期)");
    private static final String QUOTES="(?:原话|原文|原句|原评论|原弹幕|回复上文)";
    private static final Pattern QUOTE_REQUEST=Pattern.compile(QUOTES+"|怎么说的|哪条评论");
    private static final String REFUSAL="(?:不要|不用|不必|别|无需|禁止)";
    private static final String QUOTE_ACTION="(?:给我|帮我|把|查|找|发|列|翻|展示|提供|引用|读|看|贴|复述|复制|附|带|放|这些|的|\\s)";
    private static final Pattern QUOTE_REFUSAL=Pattern.compile(REFUSAL+QUOTE_ACTION+"{0,8}"+QUOTES
            +"|"+QUOTES+"[\\s，,]{0,3}"+REFUSAL+"(?:了|"+QUOTE_ACTION+")");
    public static boolean requestsQuotes(String text){
        return QUOTE_REQUEST.matcher(text).find() && !QUOTE_REFUSAL.matcher(text).find();
    }
    private static final String LIKE_NUMBER = "(?<![0-9.])([0-9]{1,10})(?![0-9.])";
    private static final Pattern EXACT_LIKES = Pattern.compile(
            LIKE_NUMBER + "\\s*(?:个\\s*)?(?:点赞|赞)(?!\\s*(?:以上|以下|左右|上下|多))"
            + "|(?:点赞数|赞数)\\s*(?:为|是|等于|=)\\s*" + LIKE_NUMBER);
    private static final Pattern VAGUE_LIKES = Pattern.compile(
            "(?:至少|不少于|不低于|超过|大于|小于|不到|最多|至多|不超过|大约|差不多|约莫|约|[0-9]\\s*[-至到~～])\\s*$");

    public static Long exactHistoricalLikes(String text) {
        var query = java.text.Normalizer.normalize(text, java.text.Normalizer.Form.NFKC);
        var matches = EXACT_LIKES.matcher(query);
        Long result = null;
        while (matches.find()) {
            String before = query.substring(Math.max(0, matches.start() - 14), matches.start());
            if (VAGUE_LIKES.matcher(before).find()) return null;
            long likes = Long.parseLong(matches.group(1) == null ? matches.group(2) : matches.group(1));
            if (result != null && result != likes) return null;
            result = likes;
        }
        return result;
    }

    private static final String TOP_QUOTE_COUNT = "(?<![0-9])([1-9]|10|[一二两三四五六七八九十])(?![0-9])";
    private static final String TOP_QUOTE_ORDER = "(?:最赞|点赞最多|获赞最高|赞数最多|获赞最多)";
    private static final Pattern TOP_LIKED_QUOTES = Pattern.compile(
            TOP_QUOTE_COUNT + "\\s*(?:条|则|句)\\s*" + TOP_QUOTE_ORDER
            + "|" + TOP_QUOTE_ORDER + "的?\\s*(?:前\\s*)?" + TOP_QUOTE_COUNT + "\\s*(?:条|则|句)");

    public static Integer topLikedHistoricalQuotes(String text) {
        var match = TOP_LIKED_QUOTES.matcher(java.text.Normalizer.normalize(text, java.text.Normalizer.Form.NFKC));
        if (!match.find()) return null;
        String number = match.group(1) == null ? match.group(2) : match.group(1);
        if (number.charAt(0) <= '9') return Integer.valueOf(number);
        if ("两".equals(number)) return 2;
        return "一二三四五六七八九十".indexOf(number) + 1;
    }

    public static boolean historicalQuotes(Specification task){
        return task!=null && "resource.lookup".equals(task.type())
                && Boolean.TRUE.equals(task.conditions().get("report_reference_required"))
                && Boolean.TRUE.equals(task.conditions().get("historical_quotes_requested"));
    }
    public record Choice(long videoId,LocalDate publicationDate){}
    public static Optional<Choice> chosenCandidate(com.tianmu.agent.core.AgentTypes.Snapshot origin,String reply){
        return origin.route()==com.tianmu.agent.core.PreparationTypes.Route.CLARIFY
                || origin.task()!=null && semanticLookup(origin.task().specification())
                || origin.preparation()!=null && semanticLookup(origin.preparation().specification())
                ?chosenCandidate(origin.clarification(),reply):Optional.empty();
    }
    public static String candidateQuestion(List<Candidate> candidates,boolean hasMore){
        return candidateQuestion(CANDIDATE_HEADER,candidates,hasMore);
    }
    public static String recentQuestion(List<Candidate> candidates,boolean hasMore){
        return candidateQuestion(RECENT_HEADER,candidates,hasMore);
    }
    /** Suggestions can change display order only. A title fragment never selects an analysis target. */
    public static String unconfirmedTitleQuestion(List<Candidate> recent, Candidate suggestion, boolean hasMore) {
        var choices = new LinkedHashSet<Candidate>();
        if (suggestion != null && recent.contains(suggestion)) {
            choices.add(suggestion);
            // Keep similarly named titles visible even if the planner suggested just one recent upload.
            var pairs = new HashSet<String>();
            var title = suggestion.title();
            for (int i = 1; i < title.length(); i++) {
                if (Character.UnicodeScript.of(title.charAt(i-1)) == Character.UnicodeScript.HAN
                        && Character.UnicodeScript.of(title.charAt(i)) == Character.UnicodeScript.HAN)
                    pairs.add(title.substring(i-1, i+1));
            }
            pairs.removeAll(Set.of("日常","视频","记录","评测","上手","教程","实测","开箱"));
            recent.stream().filter(item -> pairs.stream().anyMatch(item.title()::contains)).forEach(choices::add);
        }
        if (choices.isEmpty()) return "尚未找到可确定的目标视频。请搜索其他作品、浏览全部视频或提供视频号。";
        return recentQuestion(List.copyOf(choices), hasMore || choices.size() > 5);
    }
    private static String candidateQuestion(String header,List<Candidate> candidates,boolean hasMore){
        var question=new StringBuilder(header);
        int position=0;
        for(var candidate:candidates.stream().limit(5).toList()){
            String title=candidate.title().replaceAll("[\\r\\n\\p{Cntrl}]+"," ").strip();
            int end=title.offsetByCodePoints(0,Math.min(title.codePointCount(0,title.length()),70));
            question.append("\n").append(++position).append(". ").append(title,0,end)
                    .append("（视频").append(candidate.videoId()).append(" · ")
                    .append(candidate.publishedAt().atZone(com.tianmu.agent.core.DanmakuTypes.ZONE).toLocalDate()).append("）");
        }
        if(hasMore)question.append("\n还有其他匹配的视频，可以补充更准确的片名。");
        if(candidates.size()==1 && !hasMore)
            return question.append("\n如果是这条，可以回复“确认”或“第一个”；也可以回复片名关键词、视频ID或粘贴视频链接。").toString();
        return question.append("\n可以回复“第一个”、“第二个”、片名关键词或视频ID。").toString();
    }
    public static Optional<Choice> chosenCandidate(String question,String reply){
        if(question==null || !(question.startsWith(CANDIDATE_HEADER) || question.startsWith(RECENT_HEADER)))return Optional.empty();
        String first=reply.strip().split("[，,。；;！？!?\\n]",2)[0].strip();
        var ordinal=ORDINAL.matcher(first);
        int index=0;
        if(ordinal.find()){
            char digit=ordinal.group(1).charAt(0);
            index=digit=='两'?2:Character.isDigit(digit)?Character.digit(digit,10):"一二三四五".indexOf(digit)+1;
        }
        var id=com.tianmu.agent.core.DanmakuTarget.matcher(first);
        String identifier=id.find()?id.group(1):null;
        String titleKey=titleKey(first.replaceFirst("^(?:就|选|是)\\s*","")
                .replaceFirst("(?:那个|那条|那期|这条|这期)$",""));
        var matches=new ArrayList<Choice>();
        var allRows=new ArrayList<Choice>();
        var rows=CANDIDATE_ROW.matcher(question);
        while(rows.find()) {
            var rowChoice=new Choice(Long.parseLong(rows.group(3)),LocalDate.parse(rows.group(4)));
            allRows.add(rowChoice);
            if(index>0?index==Integer.parseInt(rows.group(1))
                    :identifier!=null?identifier.equals(rows.group(3))
                    :!titleKey.isBlank() && titleKey(rows.group(2)).contains(titleKey))
                matches.add(rowChoice);
        }
        if(matches.isEmpty() && allRows.size()==1 && index==0 && identifier==null
                && first.matches("(?:确认|确定|就是这条|就是这期|就是这个|就这条|就这期|就这个|是这条|是这期|是|是的|没错|对|对的|好|好的)"))
            return Optional.of(allRows.get(0));
        return matches.size()==1?Optional.of(matches.get(0)):Optional.empty();
    }
    private static String titleKey(String value){
        return value.replaceAll("[\\p{P}\\p{Z}\\s]+","").toLowerCase(Locale.ROOT);
    }
    private static boolean hasVideoItems(ToolResult result){
        return result.data()!=null && result.data().get("items") instanceof List<?> rows && !rows.isEmpty();
    }
    private static boolean isUnfilteredVideoListing(ToolResult result){
        if(result.data()==null)return false;
        Object flag=result.data().get("unfiltered_listing");
        if(flag instanceof Boolean explicit)return explicit;
        return Objects.toString(result.data().get("query"),"").isBlank()
                && result.data().get("start_date")==null
                && result.data().get("end_date")==null;
    }
    public static boolean hasEmptyFilteredVideoSearch(List<ToolResult> observations){
        if(observations==null || observations.isEmpty())return false;
        boolean emptyFiltered=false;
        for(var result:observations){
            if(!"search_my_videos".equals(result.tool()) || result.evidenceId()==null)continue;
            if(hasVideoItems(result) || isUnfilteredVideoListing(result))return false;
            emptyFiltered=true;
        }
        return emptyFiltered;
    }
    public static boolean needsSemanticVideoListing(List<ToolResult> observations){
        if(observations==null || observations.isEmpty())return true;
        int emptySearches=0;
        for(var result:observations){
            if(!"search_my_videos".equals(result.tool()) || result.evidenceId()==null)continue;
            if(hasVideoItems(result) || isUnfilteredVideoListing(result))return false;
            emptySearches++;
        }
        return emptySearches<3;
    }
    public static boolean requiresEvidence(Specification task,List<ToolResult> observations){
        if(task==null || !"resource.lookup".equals(task.type()))return false;
        if(semanticLookup(task))return needsSemanticVideoListing(observations);
        boolean report=Boolean.TRUE.equals(task.conditions().get("report_reference_required"));
        return observations.stream().noneMatch(r->r.evidenceId()!=null && (!report || "read_report".equals(r.tool())));
    }
    /** Stop at the settlement boundary, after the native call/result pair is recorded. */
    static Optional<String> exhausted(com.tianmu.agent.core.TaskTypes.PreparedTask prepared,
                                      List<com.tianmu.agent.core.AgentTypes.ToolExchange> exchanges) {
        if(prepared==null || exchanges.isEmpty() || !"resource.lookup".equals(prepared.specification().type()))
            return Optional.empty();
        var task=prepared.specification();
        var observations=exchanges.stream().map(e->e.result()).toList();
        if(!requiresEvidence(task,observations))return Optional.empty();
        var last=observations.get(observations.size()-1);
        if(!"read_history".equals(last.tool()) || last.data().containsKey("error_code"))return Optional.empty();
        // Report lookup already has a distinct read_report / ask_clarification policy which can use memory links.
        if(Boolean.TRUE.equals(task.conditions().get("report_reference_required")))return Optional.empty();
        if(REPORT_LINK.matcher(prepared.originalQuery()).find() ||
                observations.stream().anyMatch(r->REPORT_LINK.matcher(r.data().toString()).find()))return Optional.empty();
        var pages=observations.stream().filter(r->"read_history".equals(r.tool()) && !r.data().containsKey("error_code")).toList();
        boolean stalled=pages.size()>1 && Objects.equals(last.data().get("messages"),pages.get(pages.size()-2).data().get("messages"))
                && Objects.equals(last.data().get("next_before"),pages.get(pages.size()-2).data().get("next_before"));
        if(!stalled && !Boolean.FALSE.equals(last.data().get("more_available")))return Optional.empty();
        return Optional.of("当前历史中没有可核验的目标。请提供视频编号、准确标题或报告链接。");
    }
    private static ModelInstructions selectAction(ModelContext context, String requiredTool) {
        boolean semantic=context.task()!=null && semanticLookup(context.task().specification());
        String action = semantic?switch (Objects.toString(requiredTool,"")) {
            case "read_skill" -> "先读取 resource-discovery Skill，以获得本人视频查找工具。";
            case "search_my_videos" -> hasEmptyFilteredVideoSearch(context.observations())
                    ? "上次按关键词或日期筛选查得 0 条视频（原标题未必包含用户口语说法）。请立刻再次调用 search_my_videos，严禁传入 query、start_date、end_date，只传 {\"limit\": 20} 列出作者全部近期视频，再从中按含义挑出候选。"
                    : "原标题查找没有结果。直接调用 search_my_videos 列出最近的本人视频：只传 {\"limit\": 20}，不要传 query、start_date 或 end_date。";
            default -> "依据已获得的本人视频标题，挑出所有合理候选并用 ask_clarification 请用户确认。候选写明“视频”加真实 ID，不能猜 ID，也不能声称见过片内情节。没有合理候选时只询问更准确的片名。";
        }:switch (Objects.toString(requiredTool,"")) {
            case "read_skill" -> "本轮先读取 resource-discovery Skill，以开放已有报告读取工具。";
            case "read_report" -> "已有报告链接已在当前问题或历史工具结果中给出，不要再搜索历史。提取该链接的 run_id 与 artifact_id，读取报告；找原话时用报告证据调用 search_feedback，回答选题与结论时读取 topics。";
            case "search_feedback" -> "用 read_report 返回的 evidence_id 调用 search_feedback。query 填用户正在找的一个原话关键词，不加引号、不写成一句问题。系统直接向用户展示命中的原话、可证实的回复上文和时间字段。";
            case "ask_clarification" -> "当前可读历史已检索结束，没有找到可验证的报告引用。请用户提供报告链接，不猜测报告编号。";
            default -> "";
        };
        return "required".equals(requiredTool)
                ? new ModelInstructions(ModelInstructions.ToolChoice.REQUIRE_ANY,null,action,false)
                : ModelInstructions.requireNamed(requiredTool,action);
    }
    public static String requiredTool(ModelContext context) {
        var choice = modelInstructions(context);
        return switch (choice.toolChoice()) {
            case AUTO -> null;
            case REQUIRE_ANY -> "required";
            case REQUIRE_NAMED -> choice.toolName();
        };
    }

    static ModelInstructions modelInstructions(ModelContext context){
        var task=context.task()==null?null:context.task().specification();
        if(historicalQuotes(task) && context.observations().stream().anyMatch(r->"read_report".equals(r.tool())
                && r.evidenceId()!=null && r.data().containsKey("request"))
                && context.availableTools().stream().anyMatch(t->"search_feedback".equals(t.name())))return selectAction(context,"search_feedback");
        if(!requiresEvidence(task,context.observations()))return ModelInstructions.automatic();
        if(semanticLookup(task)){
            if(context.availableTools().stream().anyMatch(tool->tool.name().equals("search_my_videos")))return selectAction(context,"search_my_videos");
            if(!context.activeSkills().contains("resource-discovery")
                    && context.availableTools().stream().anyMatch(tool->tool.name().equals("read_skill")))return selectAction(context,"read_skill");
        }
        if(!Boolean.TRUE.equals(task.conditions().get("report_reference_required")))return semanticLookup(task)?selectAction(context,"required"):ModelInstructions.requireAny();
        var names=context.availableTools().stream().map(t->t.name()).collect(java.util.stream.Collectors.toSet());
        if(!names.contains("read_report"))return names.contains("read_skill")?ACTIVATE_DISCOVERY:ModelInstructions.requireAny();
        String references=context.task().originalQuery()+"\n"+context.memory().recent().stream().map(m->m.text()).collect(java.util.stream.Collectors.joining("\n"))
                +"\n"+context.observations().stream().map(r->r.data().toString()).collect(java.util.stream.Collectors.joining("\n"));
        if(REPORT_LINK.matcher(references).find())return READ_REPORT;
        boolean exhausted=context.observations().stream().anyMatch(r->"read_history".equals(r.tool()) && Boolean.FALSE.equals(r.data().get("more_available")));
        if(!exhausted && names.contains("read_history"))return ModelInstructions.requireNamed("read_history", "");
        if(!exhausted && names.contains("read_skill") && !context.activeSkills().contains("resource-discovery"))return ACTIVATE_DISCOVERY;
        return names.contains("ask_clarification")?CLARIFY_REFERENCE:ModelInstructions.requireAny();
    }
    public static boolean semanticLookup(Specification task){
        return task!=null && "resource.lookup".equals(task.type()) && Boolean.TRUE.equals(task.conditions().get("semantic_video_lookup"));
    }
    public static Optional<String> semanticQuestion(Specification task,List<ToolResult> observations,String proposal){
        if(!semanticLookup(task))return Optional.empty();
        var candidates=new LinkedHashMap<String,Candidate>();
        boolean more=false;
        for(var result:observations){
            if(!"search_my_videos".equals(result.tool()) || result.evidenceId()==null
                    || !(result.data().get("items") instanceof List<?> rows))continue;
            more|=!Boolean.TRUE.equals(result.data().get("complete"));
            for(Object item:rows)if(item instanceof Map<?,?> row){
                try{
                    var candidate=new Candidate(Objects.toString(row.get("videoId"),""),Objects.toString(row.get("title"),""),
                            row.get("durationMs") instanceof Number n?n.longValue():0,
                            java.time.Instant.parse(Objects.toString(row.get("publishedAt"),"")));
                    candidates.putIfAbsent(candidate.videoId(),candidate);
                }catch(IllegalArgumentException|java.time.DateTimeException invalid){
                    // Invalid metadata is never offered as an executable selection.
                }
            }
        }
        if(candidates.isEmpty())return question(task,List.of());
        var proposedIds=com.tianmu.agent.core.DanmakuTarget.matcher(Objects.toString(proposal,"")).results()
                .map(match->match.group(1)).collect(java.util.stream.Collectors.toSet());
        var proposed=candidates.values().stream().filter(candidate->proposedIds.contains(candidate.videoId())).toList();
        return Optional.of(recentQuestion(proposed.isEmpty()?List.copyOf(candidates.values()):proposed,
                proposed.isEmpty() && (more || candidates.size()>5)));
    }
    public static Optional<String> question(Specification task,List<ToolResult> observations){
        if(task==null || !"resource.lookup".equals(task.type()) || !Boolean.TRUE.equals(task.conditions().get("selection_required")))return Optional.empty();
        List<?> candidates=List.of();
        for(var result:observations)if("search_my_videos".equals(result.tool()) && result.data().get("items") instanceof List<?> rows)candidates=rows;
        var question=new StringBuilder(candidates.isEmpty()?"尚未找到可确定的目标视频。":"请确认要分析的视频：");
        int option=0;
        for(Object item:candidates.stream().limit(5).toList())if(item instanceof Map<?,?> row){
            String title=Objects.toString(row.get("title"),"");int end=Math.min(96,title.length());
            if(end>0 && Character.isHighSurrogate(title.charAt(end-1)))end--;
            question.append("\n").append(++option).append(". ").append(title,0,end).append("（视频").append(Objects.toString(row.get("videoId"),"")).append("）");
        }
        question.append("\n请回复“视频ID”（例如“视频1001”），或补充更准确的标题、发布时间。选定后再继续分析。");
        return Optional.of(question.toString());
    }
}
