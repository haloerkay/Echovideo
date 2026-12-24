package com.orangecode.tianmu.controller;

import com.orangecode.tianmu.application.CommentWatch;
import com.orangecode.tianmu.application.CurrentUser;
import com.orangecode.tianmu.common.BaseResponse;
import com.orangecode.tianmu.common.ErrorCode;
import com.orangecode.tianmu.common.ResultUtils;
import com.orangecode.tianmu.exception.BusinessException;
import org.springframework.http.CacheControl;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/creator")
public class CommentWatchController {
    private final CommentWatch watch;
    private final CurrentUser user;

    public CommentWatchController(CommentWatch watch, CurrentUser user) {
        this.watch = watch;
        this.user = user;
    }

    public record Settings(Boolean enabled) {}
    public record Reply(String text) {}
    public record CommentReplyRequest(String videoId, String content) {}
    public record BatchApproveRequest(List<CommentWatch.BatchApproveInput> items) {}
    public record BatchDismissRequest(List<String> commentIds) {}
    public record BatchUndoRequest(List<String> commentIds, String opType, String batchKey) {
        public BatchUndoRequest(List<String> commentIds, String opType) {
            this(commentIds, opType, null);
        }
    }

    @GetMapping("/videos/{videoId}/comment-watch")
    public ResponseEntity<BaseResponse<CommentWatch.Page>> view(
            @PathVariable long videoId,
            @RequestParam(required = false) String before,
            @RequestParam(required = false) String tab,
            @RequestParam(required = false) Integer page,
            @RequestParam(required = false) Boolean hidePlayerReplied,
            @RequestParam(required = false) String historyFilter) {
        return ResponseEntity.ok().cacheControl(CacheControl.noStore())
            .body(ResultUtils.success(watch.view(user.requireUserId(), videoId, parseOptionalId(before),
                tab, page, hidePlayerReplied, historyFilter)));
    }

    @PutMapping("/videos/{videoId}/comment-watch")
    public BaseResponse<Boolean> settings(@PathVariable long videoId, @RequestBody Settings settings) {
        long actor = user.requireUserId();
        if (settings == null || settings.enabled() == null) throw new BusinessException(ErrorCode.PARAMS_ERROR);
        watch.setEnabled(actor, videoId, settings.enabled());
        return ResultUtils.success(true);
    }

    @PostMapping("/videos/{videoId}/comment-watch/{commentId}/approve")
    public BaseResponse<Boolean> approve(@PathVariable long videoId, @PathVariable long commentId, @RequestBody Reply reply) {
        if (reply == null) throw new BusinessException(ErrorCode.PARAMS_ERROR);
        watch.approve(user.requireUserId(), videoId, commentId, reply.text());
        return ResultUtils.success(true);
    }

    @PostMapping("/videos/{videoId}/comment-watch/{commentId}/dismiss")
    public BaseResponse<Boolean> dismiss(@PathVariable long videoId, @PathVariable long commentId) {
        watch.dismiss(user.requireUserId(), videoId, commentId);
        return ResultUtils.success(true);
    }

    @PostMapping("/comments/{commentId}/reply")
    public BaseResponse<CommentWatch.ReplyResult> replyToComment(
            @PathVariable long commentId,
            @RequestBody CommentReplyRequest request) {
        long actor = user.requireUserId();
        if (request == null || request.videoId() == null || request.videoId().isBlank()) {
            throw new BusinessException(ErrorCode.PARAMS_ERROR);
        }
        long videoId = parseRequiredId(request.videoId());
        return ResultUtils.success(watch.replyToComment(actor, commentId, videoId, request.content()));
    }

    @GetMapping("/comment-watch/videos")
    public ResponseEntity<BaseResponse<CommentWatch.VideoOverview>> overview() {
        return ResponseEntity.ok().cacheControl(CacheControl.noStore())
            .body(ResultUtils.success(watch.overview(user.requireUserId())));
    }

    @PostMapping("/videos/{videoId}/comment-watch/batch-approve")
    public BaseResponse<CommentWatch.BatchApproveResult> batchApprove(
            @PathVariable long videoId,
            @RequestBody BatchApproveRequest request) {
        long actor = user.requireUserId();
        if (request == null) throw new BusinessException(ErrorCode.PARAMS_ERROR);
        return ResultUtils.success(watch.batchApprove(actor, videoId, request.items()));
    }

    @PostMapping("/videos/{videoId}/comment-watch/batch-dismiss")
    public BaseResponse<CommentWatch.BatchDismissResult> batchDismiss(
            @PathVariable long videoId,
            @RequestBody BatchDismissRequest request) {
        long actor = user.requireUserId();
        if (request == null) throw new BusinessException(ErrorCode.PARAMS_ERROR);
        return ResultUtils.success(watch.batchDismiss(actor, videoId, request.commentIds()));
    }

    @PostMapping("/videos/{videoId}/comment-watch/batch-undo")
    public BaseResponse<CommentWatch.BatchUndoResult> batchUndo(
            @PathVariable long videoId,
            @RequestBody BatchUndoRequest request) {
        long actor = user.requireUserId();
        if (request == null) throw new BusinessException(ErrorCode.PARAMS_ERROR);
        return ResultUtils.success(watch.batchUndo(actor, videoId, request.commentIds(), request.opType(), request.batchKey()));
    }

    @GetMapping("/videos/{videoId}/comment-watch/pending-impact")
    public ResponseEntity<BaseResponse<CommentWatch.PendingImpact>> pendingImpact(@PathVariable long videoId) {
        return ResponseEntity.ok().cacheControl(CacheControl.noStore())
            .body(ResultUtils.success(watch.pendingImpact(user.requireUserId(), videoId)));
    }

    @PostMapping("/videos/{videoId}/comment-watch/stop")
    public BaseResponse<CommentWatch.StopResult> stopWatch(@PathVariable long videoId) {
        return ResultUtils.success(watch.stopWatch(user.requireUserId(), videoId));
    }

    @PostMapping("/videos/{videoId}/comment-watch/items/{commentId}/retry")
    public BaseResponse<CommentWatch.RetryResult> retry(
            @PathVariable long videoId,
            @PathVariable long commentId,
            @RequestBody Reply reply) {
        long actor = user.requireUserId();
        if (reply == null) throw new BusinessException(ErrorCode.PARAMS_ERROR);
        return ResultUtils.success(watch.retry(actor, videoId, commentId, reply.text()));
    }

    @GetMapping("/comment-watch/adoption-summary")
    public ResponseEntity<BaseResponse<CommentWatch.AdoptionSummary>> adoptionSummary(
            @RequestParam(required = false) String videoId,
            @RequestParam(required = false) String range) {
        return ResponseEntity.ok().cacheControl(CacheControl.noStore())
            .body(ResultUtils.success(watch.adoptionSummary(user.requireUserId(), parseOptionalId(videoId), range)));
    }

    private static Long parseOptionalId(String raw) {
        if (raw == null || raw.isBlank()) return null;
        return parseRequiredId(raw);
    }

    private static long parseRequiredId(String raw) {
        try {
            return Long.parseLong(raw.strip());
        } catch (NumberFormatException e) {
            throw new BusinessException(ErrorCode.PARAMS_ERROR);
        }
    }
}
