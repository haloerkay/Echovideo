package com.tianmu.agent.api;

import com.tianmu.agent.access.IdentityPort;
import com.tianmu.agent.core.AgentException;
import com.tianmu.agent.query.VideoSearchPort;
import com.tianmu.agent.runtime.control.CallControl;
import com.tianmu.agent.runtime.control.CancellationToken;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.*;

/** The browser checks access before mounting the workspace; data endpoints still authorize independently. */
@RestController
@RequestMapping("/api/agent/videos")
public final class CreatorAccessController {
    private static final int MAX_VIDEOS_OFFSET = 1000;
    private final IdentityPort identity;
    private final ObjectProvider<VideoSearchPort> videoSearch;

    public CreatorAccessController(IdentityPort identity) {
        this(identity, null);
    }

    @Autowired
    public CreatorAccessController(IdentityPort identity, ObjectProvider<VideoSearchPort> videoSearch) {
        this.identity = identity;
        this.videoSearch = videoSearch;
    }

    @GetMapping("/{videoId}/access")
    public Map<String, Object> access(@PathVariable long videoId, @RequestHeader(value="Authorization", required=false) String auth) {
        if (auth == null || !auth.startsWith("Bearer ")) throw new AgentException("UNAUTHORIZED", "Login required");
        if (videoId <= 0) throw new AgentException("INVALID_REQUEST", "Invalid video ID");
        var scope = identity.forCreate(auth.substring(7), "视频" + videoId, null);
        if (!scope.videoIds().contains(videoId)) throw new AgentException("FORBIDDEN", "Only the video author may open the assistant");
        return Map.of("videoId", Long.toString(videoId), "allowed", true);
    }

    @GetMapping("/mine")
    public Map<String, Object> mine(
            @RequestParam(value = "query", required = false, defaultValue = "") String query,
            @RequestParam(value = "offset", required = false, defaultValue = "0") int offset,
            @RequestParam(value = "limit", required = false, defaultValue = "10") int limit,
            @RequestHeader(value = "Authorization", required = false) String auth) {
        if (auth == null || !auth.startsWith("Bearer ")) throw new AgentException("UNAUTHORIZED", "Login required");
        return videos(query,offset,limit,null,auth);
    }

    @GetMapping("/mine/history")
    public Map<String, Object> history(@RequestParam("beforeVideoId") long cursor,
            @RequestHeader(value = "Authorization", required = false) String auth) {
        if (auth == null || !auth.startsWith("Bearer ")) throw new AgentException("UNAUTHORIZED", "Login required");
        if (cursor <= 0) throw new AgentException("INVALID_REQUEST", "Invalid history cursor");
        return videos("",0,10,cursor,auth);
    }

    private Map<String,Object> videos(String query,int offset,int limit,Long cursor,String auth) {
        if (query == null || query.length() > 120 || offset < 0 || offset > MAX_VIDEOS_OFFSET || limit < 1 || limit > 20) {
            throw new AgentException("INVALID_REQUEST", "Invalid video search parameters");
        }
        var owner = identity.authenticate(auth.substring(7));
        var search = videoSearch == null ? null : videoSearch.getIfAvailable();
        if (search == null) {
            return Map.of("items", List.of(), "nextOffset", offset, "hasMore", false);
        }
        var request = new VideoSearchPort.Search(query.strip(), null, null, offset, limit, cursor);
        var control = new CallControl(Instant.now().plusSeconds(10), new CancellationToken());
        var page = search.search(request, owner, control);
        var items = page.items().stream().map(candidate -> Map.<String, Object>of(
                "videoId", candidate.videoId(),
                "title", candidate.title(),
                "durationMs", candidate.durationMs(),
                "publishedAt", candidate.publishedAt().toString()
        )).toList();
        int nextOffset = page.nextOffset();
        boolean hasMore = page.hasMore() && nextOffset > offset && nextOffset <= MAX_VIDEOS_OFFSET;
        return Map.of("items", items, "nextOffset", Math.min(nextOffset, MAX_VIDEOS_OFFSET), "hasMore", hasMore);
    }
}
