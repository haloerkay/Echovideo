package com.orangecode.tianmu.controller;

import com.orangecode.tianmu.application.*;
import com.orangecode.tianmu.common.*;
import com.orangecode.tianmu.exception.BusinessException;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/creator")
public class CreatorWorkspaceController {
    private final CreatorWorkspace workspace;
    private final CurrentUser user;
    public CreatorWorkspaceController(CreatorWorkspace workspace,CurrentUser user) { this.workspace=workspace; this.user=user; }
    public record StatusChange(int expectedStatus,int status) {}
    @GetMapping("/videos")
    public BaseResponse<?> videos(@RequestParam(defaultValue="1") int page,
                                  @RequestParam(required=false) Integer status) {
        return ResultUtils.success(workspace.videos(user.requireUserId(), page, status));
    }
    @PatchMapping("/videos/{id}") public BaseResponse<?> edit(@PathVariable long id,@RequestBody CreatorWorkspace.Edit input) { workspace.edit(user.requireUserId(),id,input); return ResultUtils.success(true); }
    @PutMapping("/videos/{id}/status") public BaseResponse<?> status(@PathVariable long id,@RequestBody StatusChange input) { workspace.status(user.requireUserId(),id,input.expectedStatus(),input.status()); return ResultUtils.success(true); }
    @DeleteMapping("/videos/{id}") public BaseResponse<?> delete(@PathVariable long id) { workspace.deleteVideo(user.requireUserId(),id); return ResultUtils.success(true); }
    @GetMapping("/feedback")
    public BaseResponse<?> feedback(@RequestParam String source,
                                    @RequestParam(defaultValue="1") int page,
                                    @RequestParam(required=false) String videoId,
                                    @RequestParam(required=false) String replyStatus,
                                    @RequestParam(required=false) String keyword) {
        return ResultUtils.success(workspace.feedback(user.requireUserId(), source, page, parseOptionalId(videoId), replyStatus, keyword));
    }
    @DeleteMapping("/feedback/{source}/{id}") public BaseResponse<?> deleteFeedback(@PathVariable String source,@PathVariable long id) { workspace.deleteFeedback(user.requireUserId(),source,id,null); return ResultUtils.success(true); }
    private static Long parseOptionalId(String raw) {
        if (raw == null || raw.isBlank()) return null;
        try {
            return Long.parseLong(raw.strip());
        } catch (NumberFormatException e) {
            throw new BusinessException(ErrorCode.PARAMS_ERROR);
        }
    }
}
