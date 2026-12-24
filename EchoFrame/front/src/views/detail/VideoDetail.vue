<template>
  <div class="videoDetail" :class="{ 'videoDetail--assistant-open': assistantOpen }">
    <HeaderBar :isFixHeaderBar="true"></HeaderBar>
    <div class="video-container">
      <!-- 左边视频区域 -->
      <div ref="playerColumn" class="left-container">
        <!-- 标题、排名、播放数、弹幕数、发布时间 -->
        <div class="video-info-container">
          <h1 :title="videoDetail.title" class="video-title">{{ videoDetail.title }}</h1>
          <div class="video-info-detail">
            <div class="video-info-detail-list">
              <span class="view item">
                <i class="iconfont icon-bofangshu"></i>
                &nbsp;{{ handleNum(videoDetail.viewCount) }}&nbsp;
              </span>
              <span class="danmu item">
                <i class="iconfont icon-danmushu"></i>
                &nbsp;{{ handleNum(danmuList.length) }}&nbsp;
              </span>
              <span class="date item">
                {{ formatStandardDateTime(videoDetail.createTime) }}
              </span>
              <span class="copyright item" v-if="true">
                <i class="iconfont icon-jinzhi"></i>
                未经作者授权，禁止转载
              </span>
            </div>
          </div>
        </div>
        <!-- 播放器组件 -->
        <Artplayer @playback-position="updateAssistantPlayback" @watch-progress="recordWatchProgress"
          ref="artplayerRef"
          v-if="videoDetail.fileUrl"
          :videoUrl="mediaVideoUrl(videoDetail.fileUrl)"
          :poster="mediaUrl(videoDetail.coverUrl, 960)"
          :videoId="videoDetail.videoId"
          @sendDanmu="sendDanmu"
          :onlineUserCount="onlineUserCount"
          :danmuList="danmuList"
          :seekTimePoint="seekTimePoint"
          :isSelfDanmu="isSelfDanmu"
        />
        <!-- <div style="height: 424px; width: 672px; background: black"></div> -->
        <!-- 三连转发 -->
        <div class="video-toolbar-container">
          <!-- 左边的互动操作——点赞、不喜欢、投币、收藏、分享 -->
          <div class="video-toolbar-left">
            <!-- 点赞 -->
            <div class="toolbar-left-item-wrap">
              <div
                class="video-toolbar-left-item"
                :class="{ on: isLike }"
                role="button" tabindex="0" :aria-pressed="isLike"
                :aria-label="`点赞 ${fullInteractionCount(likeCount)} 次`"
                :title="`点赞 ${fullInteractionCount(likeCount)} 次，长按一键三连`"
                @keydown.enter.prevent="handleGood" @keydown.space.prevent="handleGood"
                @mousedown="startLongPress('like')"
                @mouseup="endLongPress('like')"
              >
                <i class="iconfont icon-dianzan btn" ref="likeBtn">
                  <canvas class="progress-ring" ref="likeProgress"></canvas>
                </i>
                <span class="video-toolbar-label">点赞</span><span class="video-toolbar-item-text">{{ compactInteractionCount(likeCount) }}</span>
                <div
                  class="dianzan-gif"
                  :class="false ? 'gif-show' : 'gif-hide'"
                >
                  <img src="@/assets/img/icon_hot.png" alt="" v-if="false" />
                </div>
              </div>
            </div>
            <!-- 投币 -->
            <div
              class="toolbar-left-item-wrap"
            >
              <div
                class="video-toolbar-left-item"
                :class="{ on: isCoin }"
                role="button" tabindex="0" :aria-pressed="isCoin"
                :aria-label="`投币 ${fullInteractionCount(coinCount)} 枚`"
                :title="`投币 ${fullInteractionCount(coinCount)} 枚${isCoin ? '，对本稿件的投币数已经用完' : ''}`"
                @keydown.enter.prevent="handleCoin" @keydown.space.prevent="handleCoin"
                @click="handleCoin"
              >
                <i class="iconfont icon-toubi btn" ref="coinBtn"
                  ><canvas class="progress-ring" ref="coinProgress"></canvas
                ></i>
                <span class="video-toolbar-label">投币</span><span class="video-toolbar-item-text">{{ compactInteractionCount(coinCount) }}</span>
              </div>
            </div>
            <!-- 收藏 -->
            <div class="toolbar-left-item-wrap">
              <div
                class="video-toolbar-left-item"
                :class="{ on: isFavorite }"
                role="button" tabindex="0" :aria-pressed="isFavorite"
                :aria-label="`收藏 ${fullInteractionCount(favoriteCount)} 次`"
                :title="`收藏 ${fullInteractionCount(favoriteCount)} 次`"
                @keydown.enter.prevent="handleCollect" @keydown.space.prevent="handleCollect"
                @click="handleCollect"
              >
                <i class="iconfont icon-shoucang1 btn" ref="collectBtn">
                  <canvas class="progress-ring" ref="collectProgress"></canvas>
                </i>
                <span class="video-toolbar-label">收藏</span><span class="video-toolbar-item-text">{{ compactInteractionCount(favoriteCount) }}</span>
              </div>
            </div>
          </div>
        </div>
        <!-- 视频简介和评论区 -->
        <div class="left-container-under-player">
          <!-- 简介 -->
          <div
            class="video-desc-container"
            ref="descriptionSection"
          >
            <div
              class="basic-desc-info"
              :class="{ 'is-collapsed': !showAllDesc }"
            >
              <span
                ref="descriptionText"
                id="video-description-text"
                class="desc-info-text"
                v-html="handleLinkify(videoDetail.description)"
              ></span>
            </div>
            <div class="toggle-btn" v-if="descTooLong">
              <button type="button" class="toggle-btn-text" :aria-expanded="showAllDesc" aria-controls="video-description-text" @click="toggleDescription">
                {{ showAllDesc ? "收起" : "展开更多" }}
              </button>
            </div>
          </div>
          <!-- 分类、标签 -->
          <div class="video-tag-container" v-if="videoDetail.tags">
            <div
              class="tag-container"
              v-for="(item, index) in JSON.parse(videoDetail.tags)"
              :key="index"
            >
              <a
                :href="$router.resolve(`/search/video?keyword=${item}`).href"
                target="_blank"
                class="tag-link"
                >{{ item }}</a
              >
            </div>
          </div>
          <!-- 评论 -->
          <CommentIndex
            :commentCount="commentCount"
            :authorUid="videoDetail.userId"
            :addOneComment="addOneComment"
            :delOneComment="delOneComment"
          ></CommentIndex>
        </div>
      </div>
      <!-- 右边弹幕列表、推荐视频区域 -->
      <div class="right-container">
        <div class="right-container-inner">
          <!-- UP主信息 -->
          <div class="up-panel-container">
            <div class="up-info-container">
              <!-- up主头像 -->
              <div class="up-info--left">
                <div class="up-avatar-wrap">
                      <a
                        :href="$router.resolve(`/user/${videoUserInfo.userId}`).href"
                        target="_blank"
                        rel="noopener"
                        :aria-label="`查看 ${videoUserInfo.nickname || '创作者'} 的主页`"
                        class="up-avatar"
                      >
                        <VAvatar
                          :img="videoUserInfo.avatar"
                          :size="48"
                        ></VAvatar>
                      </a>
                </div>
              </div>
              <!-- 关注信息 -->
              <div class="up-info--right">
                <!-- up主信息 -->
                <div class="up-info__detail">
                  <div class="up-detail-top">
                    <a
                      :href="$router.resolve(`/user/${videoDetail.userId}`).href"
                      target="_blank"
                      rel="noopener"
                      :title="videoUserInfo.nickname"
                      class="up-name"
                      >{{ videoUserInfo.nickname }}</a
                    >
                    <details v-if="isSourceProfile" ref="authorSourceDetails" class="author-source-details" @keydown.esc.prevent="closeAuthorSource">
                      <summary class="author-source-info" aria-label="查看来源说明" title="查看来源说明"><el-icon><InfoFilled /></el-icon></summary>
                      <div class="author-source-popover"><p class="author-source-copy">{{ authorDescription }}</p></div>
                    </details>
                  </div>
                  <div class="up-description" aria-label="个性签名" :title="authorSignature">{{ authorSignature }}</div>
                </div>
                <!-- 关注状态 -->
                <div
                  class="up-info__btn-panel"
                  v-if="videoUserInfo.userId != null && String(videoUserInfo.userId) !== String(user.userId)"
                >
                  <button
                    class="default-btn follow-btn"
                    :class="
                      videoUserInfo.follow === 1 || videoUserInfo.follow === 2
                        ? 'following'
                        : 'not-follow'
                    "
                    @click="handleFocus"
                    :aria-label="`${focusText} ${videoUserInfo.nickname || '创作者'}`"
                  >
                    {{ focusText }}
                  </button>
                </div>
              </div>
            </div>
          </div>
          <section class="operations-entry" aria-label="个人助理">
            <button type="button" class="open-assistant" @click="openAssistant">
              <span class="operations-entry-heading">
                <EchoMark /><strong>个人助手</strong>
                <time v-if="playbackLabel">{{ playbackLabel }}</time>
              </span>
              <span class="assistant-invite">{{ pages ? '查看对话示例' : '问问这条视频' }}<span aria-hidden="true">↗</span></span>
            </button>
          </section>
          <!-- 弹幕组件 -->
          <DanmuBox
            :boxHeight="playerSize.height"
            :danmuList="danmuList"
            @seek="(time) => (seekTimePoint = time)"
            @del-danmu="delDanmu"
            @sort-danmu="sortDanmu"
            :sortType="sortType"
          >
          </DanmuBox>
          <!-- 相关视频列表 -->
          <section class="recommend-list" aria-label="推荐视频" :aria-busy="recommendLoading">
            <h2 class="rec-title">推荐视频</h2>
            <div class="rec-list" v-if="recmVideoList.length">
              <div
                v-for="item in recmVideoList"
                :key="item.videoId"
                class="recommend-item"
              >
                <!-- 视频卡片 -->
                <VideoSmallCard :item="item"></VideoSmallCard>
              </div>
            </div>
            <p v-else class="recommend-empty">{{ recommendLoading ? '正在加载…' : recommendError ? '推荐视频加载失败' : '暂无推荐视频' }}</p>
          </section>
        </div>
      </div>
    </div>

  </div>
</template>

<script>
import CommentIndex from "@/components/Comment/CommentIndex.vue";
import HeaderBar from "@/components/headerBar/HeaderBar.vue";
import Artplayer from "@/components/player/Artplayer.vue";
import VAvatar from "@/components/avatar/VAvatar.vue";
import request from "@/lib/request";
import { createHistoryRecorder } from "@/lib/watch-history.mjs";
import DanmuBox from "@/components/danmu/DanmuBox.vue";
import VideoSmallCard from "@/components/VideoSmallCard/VideoSmallCard.vue";
import {
  handleNum,
  handleDuration,
  formatStandardDateTime,
} from "@/lib/utils.js";
import { ElMessage } from "element-plus";
import { getDanmuWSUrl } from "@/lib/config";
import { danmakuMessage } from "@/lib/danmaku-message.mjs";
import { danmakuItems, splitDanmaku } from "@/lib/danmaku-batch.mjs";
import { fetchUserInfo } from "@/api/user";

import {
  fetchVideoDetail,
  fetchBulletWindow,
  fetchVideoList,
  fetchLikeVideo,
  fetchLikeVideoCancel,
  fetchCollectVideo,
  fetchCollectVideoCancel,
  fetchCoinVideo,
  fetchTripleVideo,
  fetchDelDanmu,
} from "@/api/video";
import { toRaw, markRaw } from "vue";
import { createDanmakuHistoryLoader } from "@/lib/danmaku-history.mjs";
import EchoMark from "@/components/agent/EchoMark.vue";
import { useAssistantStore } from '@/store/assistant';
import { useUserStore } from "@/store/user";
import { mapState, mapActions } from "pinia";
import { mediaVideoUrl, mediaUrl } from "@/lib/media";
import { compactInteractionCount, fullInteractionCount } from '@/lib/interaction-count.mjs';
import { renderVideoDescription } from '@/lib/video-description.mjs';
export default {
  name: "VideoDetail",
  components: {
    EchoMark,
    CommentIndex,
    HeaderBar,
    Artplayer,
    VAvatar,
    DanmuBox,
    VideoSmallCard,
  },
  data() {
    return {
      pages: process.env.VUE_APP_PAGES === 'true',
      socket: null,
      videoDetail: {}, //视频详细信息
      commentCount: 0, //评论数
      historyRecorder: createHistoryRecorder((video, seconds, owner) => request({ authUserId: owner, url: `/history/${video}`, method: "PUT", data: { seconds } })),
      connectionTimer: null,
      disposed: false,
      historyLoader: null,
      historyErrorShown: false,
      danmuList: [], //弹幕数据
      likeCount: 0, // 点赞数
      coinCount: 0, // 投币数
      favoriteCount: 0, // 收藏数
      isLike: false, // 是否点赞
      isCoin: false, // 是否投币
      isFavorite: false, // 是否收藏
      likeId: "", // 点赞id，点赞后服务器返回，用于取消点赞
      favoriteId: "", // 收藏id，收藏后服务器返回，用于取消收藏
      playerSize: {
        width: 704,
        height: 442,
      },
      playerColumnObserver: null,
      onlineUserCount: 0, //在线人数
      seekTimePoint: Math.max(0, Number(this.$route.query.t) || 0), // 双击弹幕跳转的时间点
      isSelfDanmu: false, //标记websocket传输的弹幕是否自己发的弹幕
      recmVideoList: [], //推荐视频列表
      recommendLoading: true,
      recommendError: false,
      showAllDesc: false, // 是否展开简介
      descTooLong: false, // 简介太长需要展开
      sortType: 0, // 排序方式 0默认时间升序 1时间降序 2内容升序 3内容降序

      videoUserInfo: {}, //视频用户信息
      // 三连动画变量开始
      isLongPress: false, // 是否长按
      buttons: {
        like: {
          element: null,
          canvas: null,
          progress: 0,
          active: false,
        },
        collect: {
          element: null,
          canvas: null,
          progress: 0,
        },
        coin: {
          element: null,
          canvas: null,
          progress: 0,
        },
      },
      pressTimer: null,
      pressDelay: 500,
      duration: 2000,
      ctxMap: new Map(),
      // 三连动画变量结束
    };
  },
  created() {
    this.getVideoDetail();
  },
  mounted() {
    document.addEventListener('pointerdown', this.dismissAuthorSource);
    this.playerColumnObserver = new ResizeObserver(entries => {
      const width = Math.round(entries[0].contentRect.width);
      if (width && width !== this.playerSize.width) {
        this.playerSize = { width, height: Math.round(width * 9 / 16) + 60 };
        this.isDescTooLong();
      }
    });
    this.playerColumnObserver.observe(this.$refs.playerColumn);
    // 延时100ms，确保组件渲染完成，再连接websocket
    this.connectionTimer = setTimeout(() => {
      if (!this.disposed && !this.socket) this.connectWebSocket();
    }, 100);

    // 初始化三连动画变量
    this.initAllinVar();
  },
  beforeUnmount() {
    this.disposed = true;
    clearTimeout(this.connectionTimer);
    this.historyLoader?.stop();
    document.removeEventListener('pointerdown', this.dismissAuthorSource);
    this.playerColumnObserver?.disconnect();
    // 关闭websocket
    this.closeWebSocket();
  },
  computed: {
    playbackLabel() {
      const page = useAssistantStore().page;
      if (page?.videoId !== String(this.videoDetail.videoId) || page.playbackMs == null) return "";
      return handleDuration(Math.floor(page.playbackMs / 1000));
    },
    assistantOpen() { return useAssistantStore().open; },
    assistantSeekRequest() { return useAssistantStore().seekRequest; },
    authorDescription() { return String(this.videoUserInfo.description || '').trim(); },
    isSourceProfile() { return /^B站来源归档账号[；;，,：:\s]/.test(this.authorDescription); },
    authorSignature() { return this.isSourceProfile ? '暂无个性签名' : this.authorDescription || '暂无个性签名'; },
    ...mapState(useUserStore, ["user", "isLogin"]),
    isVideoAuthor() {
      return this.isLogin && this.user.userId != null && this.videoDetail.userId != null
        && String(this.videoDetail.videoId) === String(this.$route.params.videoId)
        && String(this.user.userId) === String(this.videoDetail.userId);
    },
    focusText() {
      if (this.videoUserInfo.follow === 2) {
        return "已互粉";
      }
      if (this.videoUserInfo.follow === 1) {
        return "已关注";
      }
      return "+ 关注";
    },
  },
  watch: {
    assistantSeekRequest(request) {
      if (!request || String(request.videoId) !== String(this.$route.params.videoId)) return;
      const player = this.$refs.artplayerRef?.instance;
      if (player && Number.isFinite(request.seconds) && request.seconds >= 0 && request.seconds < player.duration) player.seek = request.seconds;
    },
    async "$route.params.videoId"(value, previous) {
      if (value === previous || !value) return;
      await this.closeWebSocket();
      if (String(this.$route.params.videoId) !== String(value) || this.disposed) return;
      this.getVideoDetail();
      this.connectWebSocket();
    },
    videoDetail: {
      deep: true,
      handler(video) {
        if (String(video.videoId) === String(this.$route.params.videoId)) {
          const store = useAssistantStore();
          store.page = { videoId: String(video.videoId), title: video.title || '', playbackMs: store.page?.videoId === String(video.videoId) ? store.page.playbackMs : null };
        }
      },
    },
    isVideoAuthor: {
      immediate: true,
      handler(allowed) {
        if (allowed && this.$route.query.assistant === '1') this.openAssistant();
      },
    },
  },
  methods: {
    closeAuthorSource() { if (this.$refs.authorSourceDetails) this.$refs.authorSourceDetails.open = false; },
    dismissAuthorSource(event) {
      const details = this.$refs.authorSourceDetails;
      if (details && !details.contains(event.target)) details.open = false;
    },
    compactInteractionCount,
    fullInteractionCount,
    recordWatchProgress(milliseconds) {
      if (this.isLogin) this.historyRecorder(this.user.userId, this.$route.params.videoId, milliseconds / 1000);
    },
    updateAssistantPlayback(milliseconds) {
      this.historyLoader?.ensure(milliseconds / 1000);
      const store = useAssistantStore();
      if (store.page?.videoId === String(this.$route.params.videoId)) store.page.playbackMs = milliseconds;
    },
    mediaVideoUrl,
    mediaUrl,
    openAssistant() {
      useAssistantStore().show();
      if (this.$route.query.assistant !== '1') {
        this.$router.replace({ query: { ...this.$route.query, assistant: '1' } });
      }
    },
    ...mapActions(useUserStore, [
      "logout",
      "updateDialogVisible",
      "handleFocusAction",
      "updateUserCoin",
    ]),
    // 获取视频详细信息
    async getVideoDetail() {
      this.historyLoader?.stop();
      this.danmuList = [];
      const videoId = String(this.$route.params.videoId);
      this.historyErrorShown = false;
      this.historyLoader = markRaw(createDanmakuHistoryLoader(
        (bucket, time, id, signal) => fetchBulletWindow(videoId, bucket, time, id, signal),
        items => {
          if (String(this.$route.params.videoId) !== videoId || !items.length) return;
          this.danmuList.push(...items);
          const player = this.$refs.artplayerRef?.instance;
          if (player?.isReady) toRaw(player).plugins.artplayerPluginDanmuku.load(items);
        }, () => { if (!this.historyErrorShown) { this.historyErrorShown = true; ElMessage.warning("弹幕加载失败，稍后将自动重试"); } }));
      const history = this.historyLoader;
      try {
        const res = await fetchVideoDetail(
          this.user.userId,
          this.$route.params.videoId, false
        );
        if (history !== this.historyLoader || String(this.$route.params.videoId) !== videoId) return;
        if (res.code === 200) {
          this.videoDetail = res.data.videoDetailsResponse;
          this.commentCount = res.data.videoDetailsResponse.commentCount;
          this.likeCount = res.data.videoDetailsResponse.likeCount;
          this.coinCount = res.data.videoDetailsResponse.coinCount;
          this.favoriteCount = res.data.videoDetailsResponse.favoriteCount;
          this.historyLoader.ensure(Math.max(0, Number(this.$route.query.t) || 0));
          this.isLike = res.data.tripleActionResponse.likeId ? true : false;
          this.isCoin = res.data.tripleActionResponse.coin;
          this.isFavorite = res.data.tripleActionResponse.favoriteId
            ? true
            : false;
          this.likeId = res.data.tripleActionResponse.likeId;
          this.favoriteId = res.data.tripleActionResponse.favoriteId;

          this.loadRecommendations(res.data.videoRecommendListResponse, this.$route.params.videoId);
          // 判断简介是否太长，如果太长则显示展开按钮
          this.isDescTooLong();

          // 获取视频用户信息，主要是获取关注状态
          this.getVideoUserInfo();
        } else {
          this.recommendLoading = false;
          this.recommendError = true;
        }
      } catch (error) {
        this.recommendLoading = false;
        this.recommendError = true;
        console.log("获取视频详情失败", error);
      }
    },
    async loadRecommendations(related, currentId) {
      this.recommendLoading = true;
      this.recommendError = false;
      const seen = new Set([String(currentId)]);
      const items = [];
      const add = videos => {
        if (!Array.isArray(videos)) return;
        for (const video of videos) {
          if (video?.videoId == null || seen.has(String(video.videoId))) continue;
          seen.add(String(video.videoId));
          items.push(video);
          if (items.length >= 8) break;
        }
      };
      add(related);
      this.recmVideoList = items.slice(0, 8);
      if (items.length < 8) {
        try {
          const res = await fetchVideoList(1, 15);
          if (res.code !== 200 || !Array.isArray(res.data)) throw new Error('视频列表不可用');
          if (String(this.$route.params.videoId) !== String(currentId)) return;
          add(res.data);
          this.recmVideoList = items.slice(0, 8);
        } catch {
          this.recommendError = !items.length;
        }
      }
      this.recommendLoading = false;
    },
    async getVideoUserInfo() {
      try {
        const res = await fetchUserInfo(
          this.user.userId,
          this.videoDetail.userId
        );
        if (res.code === 200) {
          this.videoUserInfo = res.data;
        }
      } catch (error) {
        ElMessage.error(error);
      }
    },
    addOneComment() {
      this.commentCount++;
    },
    // 删除评论，delCount为删除的评论数
    delOneComment(delCount) {
      this.commentCount -= delCount;
    },
    connectWebSocket() {
      if (process.env.VUE_APP_PAGES === 'true') return;
      const socketUrl = getDanmuWSUrl(this.$route.params.videoId);
      this.socket = new WebSocket(socketUrl);
      this.socket.onopen = this.handleWSOpen;
      const active = this.socket;
      const videoId = String(this.$route.params.videoId);
      this.socket.onmessage = event => {
        if (this.socket === active && String(this.$route.params.videoId) === videoId && !this.disposed) this.handleWSMessage(event);
      };
      this.socket.onerror = this.handleWSError;
      this.socket.onclose = this.handleWSClose;
    },
    async closeWebSocket() {
      const socket = this.socket;
      this.socket = null;
      socket?.close();
    },
    handleWSOpen() {
      console.log("WebSocket 连接成功");
    },
    handleWSMessage(event) {
      this.$nextTick(() => {
        const msgData = JSON.parse(event.data);
        console.log("收到消息:", msgData);
        switch (msgData.type) {
          // websocket消息类型为1时，表示是实时在线人数
          case 1:
            this.onlineUserCount = msgData.data;
            break;
          case 2:
          case 5: {
            const rawItems = danmakuItems(msgData);
            if (splitDanmaku(rawItems, this.user.userId).own.length) this.isSelfDanmu = true;
            const items = this.historyLoader ? this.historyLoader.accept(rawItems) : rawItems;
            this.danmuList.push(...items);
            const { own, others } = splitDanmaku(items, this.user.userId);
            // Keep the current self-send mechanism; mixed batches must also load others.
            if (own.length) this.isSelfDanmu = true;
            const player = this.$refs.artplayerRef?.instance;
            if (others.length && player?.isReady) {
              toRaw(player).plugins.artplayerPluginDanmuku.load(others);
            }
            break;
          }
          case 3:
            // websocket消息类型为3时，表示是未登录发送弹幕
            ElMessage.warning("请先登录再发送弹幕");
            // 退出登录，清除登录信息
            this.logout();
            break;
          case 4:
            ElMessage.warning(msgData.data || '弹幕发送失败，请稍后重试');
            break;
        }
      });
    },
    handleWSError(error) {
      console.error("WebSocket 发生错误:", error);
    },
    handleWSClose(event) {
      console.log(`连接关闭，代码: ${event.code}, 原因如下：`);
      console.dir(event);
    },
    // 发弹幕
    sendDanmu(danmu) {
      if (this.pages) return ElMessage.info('体验版仅播放示例弹幕，不会公开发送。');
      this.isSelfDanmu = false;
      if (!this.socket || this.socket.readyState !== WebSocket.OPEN) {
        ElMessage.warning('弹幕连接尚未就绪，请稍后重试');
        return;
      }
      try {
        this.socket.send(danmakuMessage(danmu, this.user.token));
      } catch (error) {
        ElMessage.warning(error.message);
      }
    },
    // 删除弹幕
    async delDanmu(danmu) {
      try {
        const params = {
          bulletId: danmu.bulletId,
          userId: this.user.userId,
          videoId: this.$route.params.videoId,
          content: danmu.text,
        };
        const res = await fetchDelDanmu(params);
        if (res.code === 200) {
          ElMessage.success("删除弹幕成功");
          let index = this.danmuList.findIndex(
            (item) => item.bulletId === danmu.bulletId
          );
          if (index !== -1) {
            this.danmuList.splice(index, 1);
            // 切换新弹幕库
            toRaw(
              this.$refs.artplayerRef.instance
            ).plugins.artplayerPluginDanmuku.config({
              danmuku: this.danmuList,
            });
            toRaw(
              this.$refs.artplayerRef.instance
            ).plugins.artplayerPluginDanmuku.load();
          }
        }
      } catch (error) {
        ElMessage.error("删除弹幕失败：" + error);
      }
    },
    formatStandardDateTime(createTime) {
      return formatStandardDateTime(createTime);
    },
    // 点赞或取消点赞视频
    async handleGood() {
      try {
        if (this.isLogin) {
          // 判断是否已经点赞，没有则点赞，有则取消点赞
          if (!this.isLike) {
            const res = await fetchLikeVideo(
              this.user.userId,
              this.videoDetail.videoId
            );
            if (res.code === 200) {
              ElMessage.success("点赞成功");
              this.likeId = res.data; //存储点赞id，用于取消点赞
              this.likeCount++;
              this.isLike = true;
            }
          } else {
            const res = await fetchLikeVideoCancel(
              this.likeId,
              this.videoDetail.videoId
            );
            if (res.code === 200) {
              ElMessage.success("取消点赞成功");
              this.likeCount--;
              this.isLike = false;
            }
          }
        } else {
          ElMessage.warning("请先登录");
        }
      } catch (error) {
        ElMessage.warning("点赞失败：" + error);
      }
    },
    // 收藏或取消收藏视频
    async handleCollect() {
      try {
        if (this.isLogin) {
          // 判断是否已经收藏，没有则收藏，有则取消收藏
          if (!this.isFavorite) {
            const res = await fetchCollectVideo(
              this.user.userId,
              this.videoDetail.videoId
            );
            if (res.code === 200) {
              ElMessage.success("收藏成功");
              this.favoriteId = res.data; //存储收藏id，用于取消收藏
              this.favoriteCount++;
              this.isFavorite = true;
            }
          } else {
            const res = await fetchCollectVideoCancel(
              this.favoriteId,
              this.videoDetail.videoId
            );
            if (res.code === 200) {
              ElMessage.success("取消收藏成功");
              this.favoriteCount--;
              this.isFavorite = false;
            }
          }
        } else {
          ElMessage.warning("请先登录");
        }
      } catch (error) {
        ElMessage.warning("收藏失败：" + error);
      }
    },
    // 投币视频
    async handleCoin() {
      try {
        if (this.user.coinCount < 1) {
          return ElMessage.warning("硬币不足");
        }
        if (this.isLogin) {
          // 如果已经投币，则提示已经投币
          if (this.isCoin) {
            return ElMessage.info("对本稿件的投币数已经用完了");
          }
          const res = await fetchCoinVideo(
            this.user.userId,
            this.videoDetail.videoId
          );
          if (res.code === 200) {
            ElMessage.success("投币成功");
            this.coinCount++;
            this.isCoin = true;
            // 用户硬币数减一
            this.updateUserCoin();
          }
        } else {
          ElMessage.warning("请先登录");
        }
      } catch (error) {
        ElMessage.warning(error);
      }
    },
    // 一键三连视频
    async handleTriple() {
      try {
        if (this.isLogin) {
          const res = await fetchTripleVideo(
            this.user.userId,
            this.videoDetail.videoId
          );
          if (res.code === 200) {
            ElMessage.success("一键三连成功");
            // 如果没有点赞过，三连成功后，点赞数才加1，返回的数据中的goodId、collectId有值，则更新，分别存储起来用于取消点赞和取消收藏
            if (!this.isLike) {
              this.likeCount++;
              this.likeId = res.data.likeId;
              this.isLike = true;
            }
            if (!this.isFavorite) {
              this.favoriteCount++;
              this.favoriteId = res.data.favoriteId;
              this.isFavorite = true;
            }
            if (!this.isCoin) {
              this.coinCount++;
              this.isCoin = true;
              // 用户硬币数减一
              this.updateUserCoin();
            }
            // 如果三连成功，
            return Promise.resolve(res);
          }
        } else {
          ElMessage.warning("请先登录");
        }
      } catch (error) {
        ElMessage.error("一键三连失败：" + error);
      }
    },
// 处理关注和取消关注
    async handleFocus() {
      if (!this.isLogin) {
        return ElMessage.warning("请先登录");
      }
      const res = await this.handleFocusAction(
        this.user.userId,
        this.videoDetail.userId,
        this.videoUserInfo.follow
      );
      if (res && res.code === 200) {
        this.getVideoUserInfo();
      }
    },
    // 处理大于1万的数字
    handleNum(number) {
      return handleNum(number);
    },
    handleDuration(duration) {
      return handleDuration(duration);
    },
    // 判断简介长度是否过长需要收起
    isDescTooLong() {
      this.$nextTick(() => {
        const text = this.$refs.descriptionText;
        if (!text) return;
        const lineHeight = parseFloat(getComputedStyle(text).lineHeight);
        this.descTooLong = text.scrollHeight > lineHeight * 4 + 1;
      });
    },
    toggleDescription() {
      this.showAllDesc = !this.showAllDesc;
      if (!this.showAllDesc) this.$nextTick(() => {
        const section = this.$refs.descriptionSection;
        if (section.getBoundingClientRect().top < 80) section.scrollIntoView({ block: 'start' });
      });
    },
    // 处理超链接文本
    handleLinkify(text) {
      return renderVideoDescription(text);
    },
    sortDanmu(type) {
      this.sortType = type;
      switch (type) {
        case 0:
          // 时间升序
          this.danmuList.sort((a, b) => a.time - b.time);
          break;
        case 1:
          // 时间降序
          this.danmuList.sort((a, b) => b.time - a.time);
          break;
        case 2:
          // 内容升序
          this.danmuList.sort((a, b) => {
            const textA = a.text;
            const textB = b.text;
            return textA.localeCompare(textB, "zh-Hans-CN", {
              sensitivity: "accent",
            });
          });
          break;
        case 3:
          // 内容降序
          this.danmuList.sort((a, b) => {
            const textA = a.text;
            const textB = b.text;
            return textB.localeCompare(textA, "zh-Hans-CN", {
              sensitivity: "accent",
            });
          });
          break;
      }
    },

    // 三连动画方法开始
    // 初始化三连动画变量
    initAllinVar() {
      // 初始化按钮引用
      this.buttons.like.element = this.$refs.likeBtn;
      this.buttons.like.canvas = this.$refs.likeProgress;
      this.buttons.collect.element = this.$refs.collectBtn;
      this.buttons.collect.canvas = this.$refs.collectProgress;
      this.buttons.coin.element = this.$refs.coinBtn;
      this.buttons.coin.canvas = this.$refs.coinProgress;

      // 初始化Canvas上下文
      Object.keys(this.buttons).forEach((key) => {
        const ctx = this.buttons[key].canvas.getContext("2d");
        this.ctxMap.set(key, ctx);
        this.resizeCanvas(this.buttons[key].element, this.buttons[key].canvas);
      });

      // 窗口大小变化时重置Canvas
      window.addEventListener("resize", () => {
        Object.keys(this.buttons).forEach((key) => {
          this.resizeCanvas(
            this.buttons[key].element,
            this.buttons[key].canvas
          );
        });
      });
    },
    resizeCanvas(button, canvas) {
      const rect = button.getBoundingClientRect();
      canvas.width = rect.width * devicePixelRatio;
      canvas.height = rect.height * devicePixelRatio;
      const ctx = canvas.getContext("2d");
      ctx.scale(devicePixelRatio, devicePixelRatio);
    },
    drawProgress(key) {
      const button = this.buttons[key].element;
      const canvas = this.buttons[key].canvas;
      const ctx = this.ctxMap.get(key);
      const progress = this.buttons[key].progress;

      const rect = button.getBoundingClientRect();
      const centerX = rect.width / 2;
      const centerY = rect.height / 2;
      const radius = rect.width / 2 - 5;

      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.beginPath();
      ctx.arc(
        centerX,
        centerY,
        radius,
        -Math.PI / 2,
        -Math.PI / 2 + (progress / 100) * (Math.PI * 2)
      );
      ctx.strokeStyle = key === "like" ? "blue" : "#00AEEC"; // 不同按钮不同颜色
      ctx.lineWidth = 2;
      ctx.lineCap = "round";
      ctx.stroke();
    },
    async startLongPress(key) {
      this.isLongPress = false;
      if (key !== "like") return;

      // 标记激活状态
      this.buttons.like.active = true;
      this.pressTimer = setTimeout(async () => {
        // 标记长按状态
        this.isLongPress = true;
        // 如果已经三连，长按直接返回
        if (this.isLike && this.isFavorite && this.isCoin) {
          return;
        }

        // 中途取消长按直接返回
        if (!this.buttons.like.active) return;

        this.buttons.like.element.classList.add("is-holding");
        ["collect", "coin"].forEach((k) => {
          this.buttons[k].canvas.style.display = "block";
        });

        try {
          await Promise.all([
            this.startProgress("collect"),
            this.startProgress("coin"),
          ]);
          // 仅当仍处于激活状态时触发
          if (this.buttons.like.active) {
            // 进度条完成后向后端发起网络请求
            const res = await this.handleTriple();
            if (res.code === 200) {
              // 请求接口成功后再执行放大动画
              this.triggerScaleAnimation();
            }
          }
        } catch (error) {
          ElMessage.error("三连失败:" + error);
        } finally {
          // 无论成功与否都执行清理震动效果和隐藏进度条
          this.endLongPress("like");
        }
      }, this.pressDelay);
    },
    endLongPress(key) {
      if (key !== "like") return;

      clearTimeout(this.pressTimer);
      // 清除激活状态[1](@ref)
      this.buttons.like.active = false;
      this.buttons.like.element.classList.remove("is-holding");
      Object.keys(this.buttons).forEach((k) => {
        this.buttons[k].canvas.style.display = "none";
        this.buttons[k].progress = 0;
        this.drawProgress(k);
      });
      // 鼠标弹起时若不是长按状态则执行普通点击事件，点赞或取消点赞
      if (!this.isLongPress) {
        this.handleGood();
      }
    },
    startProgress(key) {
      return new Promise((resolve) => {
        let start = null;
        const animate = (timestamp) => {
          // 检查激活状态[1](@ref)
          if (!this.buttons.like.active) {
            resolve();
            return;
          }

          if (!start) start = timestamp;
          const progress = Math.min(
            ((timestamp - start) / this.duration) * 100,
            100
          );

          this.buttons[key].progress = progress;
          this.drawProgress(key);

          progress < 100 ? requestAnimationFrame(animate) : resolve();
        };
        requestAnimationFrame(animate);
      });
    },
    triggerScaleAnimation() {
      if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
      for (const { element } of Object.values(this.buttons)) {
        element.animate(
          [{ scale: 1 }, { scale: 1.08, offset: 0.4 }, { scale: 1 }],
          { duration: 240, easing: 'ease-out' }
        );
      }
    },
    // 三连动画方法结束
  },
};
</script>

<style scoped>
.operations-entry {margin-bottom:18px;}
.open-assistant {
  width:100%;
  display:grid;
  gap:18px;
  text-align:left;
  border:0;
  border-radius:12px;
  background:var(--workbench-raised);
  padding:18px 20px;
  color:var(--text1);
  cursor:pointer;
}
.operations-entry-heading,.assistant-invite {display:flex;align-items:center;gap:9px;}
.operations-entry-heading svg {font-size:21px;color:var(--workbench-accent);}
.operations-entry-heading strong {font:500 16px/24px var(--home-title);}
.operations-entry-heading time {margin-left:auto;font-size:13px;color:var(--text2);font-variant-numeric:tabular-nums;}
.assistant-invite {justify-content:space-between;font-size:14px;color:var(--text2);transition:color 150ms;}
.assistant-invite span {font-size:18px;color:var(--workbench-accent);}
.open-assistant:is(:hover,:focus-visible) .assistant-invite {color:var(--workbench-accent);}
.tag-link:is(:hover,:focus-visible) {background: var(--workbench-soft);color: var(--workbench-accent-hover);}
@media (prefers-reduced-motion: no-preference) {
  .assistant-invite span, .video-toolbar-left-item .btn {
    transition: transform 180ms var(--workbench-ease);
  }
  .open-assistant:is(:hover,:focus-visible) .assistant-invite span {transform: translate(2px,-2px);}
  .video-toolbar-left-item:is(:hover,:focus-visible) .btn {transform: translateY(-1px);}
  .video-toolbar-left-item:active .btn {transform: scale(.93);}
  .video-toolbar-left-item .btn.is-holding {transform: scale(1.08);}
}
.video-container {
  width: 100%;
  padding: 64px 32px 0;
  max-width: 1600px;
  min-width: 1080px;
  margin: 0 auto;
  display: grid;
  grid-template-columns: minmax(0,1fr) clamp(288px,22vw,352px);
  gap: 32px;
  align-items: start;
  box-sizing: border-box;
  position: relative;
}

@media (min-width:1200px) {
  .videoDetail {transition: padding-right 250ms var(--workbench-ease);}
  .videoDetail--assistant-open {padding-right: clamp(640px,38vw,850px);box-sizing:border-box;}
  .videoDetail--assistant-open .video-container {
    width: 100%;
    min-width: 0;
    max-width: 1280px;
    margin-left: auto;
    margin-right: auto;
    grid-template-columns: minmax(0,1fr);
  }
  .videoDetail--assistant-open .right-container {display:none;}
}

.left-container {
  min-width: 0;
  /*position: sticky;*/
  height: fit-content;
}

.video-info-container {
  height: 104px;
  box-sizing: border-box;
  padding-top: 22px;
}

.video-title {
  font-size: 20px;
  font-weight: 500;
  -webkit-font-smoothing: antialiased;
  color: var(--text1);
  line-height: 28px;
  margin-bottom: 6px;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.video-info-detail {
  font-size: 13px;
  color: var(--text3);
  display: flex;
  align-items: center;
  height: 24px;
  line-height: 18px;
  position: relative;
  overflow: hidden;
}

.video-info-detail-list {
  display: flex;
  align-items: center;
  overflow: hidden;
  box-sizing: border-box;
}

.video-info-detail-list .item {
  flex-shrink: 0;
  margin-right: 12px;
  overflow: hidden;
}

.video-info-detail-list .item:last-child {
  margin-right: 0;
}

.view,
.danmu,
.copyright {
  display: inline-flex;
  align-items: center;
}

.icon-bofangshu .icon-danmushu {
  font-size: 18px;
}
.date {
  text-overflow: ellipsis;
  overflow: hidden;
  white-space: nowrap;
  line-height: 24px;
  font-size: 13px;
  height: 100%;
  display: inline-block;
  vertical-align: middle;
}

.icon-jinzhi {
  font-size: 12px;
  margin-right: 4px;
  color: var(--stress_red);
}

.video-toolbar-container {
  display: flex;
  align-items: center;
  justify-content: space-between;
  /* padding-top: 16px;
  padding-bottom: 12px; */
  padding: 8px 0;
  line-height: 28px;
}

.video-toolbar-left {
  position: relative;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 24px;
  min-width: 0;
  -webkit-user-select: none;
  user-select: none;
}

.toolbar-left-item-wrap {
  position: relative;
  flex: 0 0 auto;
}

.video-toolbar-left-item {
  position: relative;
  display: -ms-flexbox;
  display: flex;
  -ms-flex-align: center;
  align-items: center;
  width: auto;
  min-width: 136px;
  min-height: 48px;
  gap: 8px;
  border-radius: 8px;
  white-space: nowrap;
  transition: color .18s, background-color .18s;
  font-size: 13px;
  color: var(--text2);
  font-weight: 500;
  cursor: pointer;
}

.video-toolbar-left-item.on,
.video-toolbar-left-item:hover {
  color: var(--brand_blue);
}

.video-toolbar-left-item .iconfont {
  flex: none;
  margin-right: 0;
  width: 36px;
  height: 36px;
  font-size: 24px;
}

.video-toolbar-left-item .icon-diancai {
  transform: translateY(2px);
}

.video-toolbar-item-text {
  flex: none;
  min-width: 5ch;
  font-size: 14px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.video-toolbar-label {flex:none;font-size:13px;}
.video-toolbar-left-item:focus-visible {outline:2px solid var(--workbench-focus);outline-offset:3px;}

.dianzan-gif {
  position: absolute;
  top: -50px;
  left: -10px;
  height: 40px;
}

.dianzan-gif img {
  height: 100%;
}

.gif-hide {
  animation: disappear 0.2s ease-out forwards;
  transform-origin: bottom;
}

.gif-show {
  animation: appear 0.2s ease-out forwards;
  transform-origin: bottom;
}

@keyframes appear {
  0% {
    opacity: 0;
    transform: translateY(5px) scale(0);
  }

  100% {
    opacity: 1;
    transform: translateY(0) scale(1);
  }
}

@keyframes disappear {
  0% {
    opacity: 1;
    transform: translateY(0) scale(1);
  }

  100% {
    opacity: 0;
    transform: translateY(5px) scale(0);
  }
}

.icon-jubao1 {
  margin-right: 10px;
}

.video-desc-container {
  margin: 16px 0;
  scroll-margin-top: 80px;
}

.basic-desc-info {
  white-space: pre-line;
  letter-spacing: 0;
  color: var(--text1);
  font-size: 15px;
  line-height: 24px;
  overflow: hidden;
}
.desc-info-text {display:block;overflow-wrap:anywhere;}
.basic-desc-info.is-collapsed .desc-info-text {display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:4;overflow:hidden;}
.desc-info-text :deep(.video-source-link) {color:var(--text_link);text-decoration:underline;text-decoration-color:var(--workbench-ring);text-underline-offset:3px;overflow-wrap:anywhere;}
.desc-info-text :deep(.video-source-link:hover) {text-decoration-color:currentColor;}

.toggle-btn {
  margin-top: 10px;
  font-size: 13px;
  line-height: 18px;
}

.toggle-btn-text {
  cursor: pointer;
  color: var(--text2);
  border:0;
  background:transparent;
  font:inherit;
  padding:4px 0;
}

.toggle-btn-text:hover {
  color: var(--brand_blue);
}

.video-tag-container {
  padding-bottom: 6px;
  margin: 16px 0 20px 0;
  border-bottom: 1px solid var(--line_regular);
  display: flex;
  flex-wrap: wrap;
}

.tag-container {
  margin: 0px 12px 8px 0;
}

.tag-link {
  color: var(--text2);
  background: var(--graph_bg_regular);
  height: 28px;
  line-height: 28px;
  border-radius: 14px;
  font-size: 13px;
  padding: 0 12px;
  box-sizing: border-box;
  transition: color 150ms, background-color 150ms;
  display: -ms-inline-flexbox;
  display: inline-flex;
  -ms-flex-align: center;
  align-items: center;
  cursor: pointer;
}

.right-container {
  min-width: 0;
  width: auto;
  flex: none;
  margin-left: 0;
  position: relative;
  pointer-events: none;
}

.right-container-inner {
  padding-bottom: 32px;
  /* position: sticky; */
}

.right-container-inner * {
  pointer-events: all;
}

.up-info-container {
  box-sizing: border-box;
  height: 104px;
  display: flex;
  align-items: flex-start;
  padding: 16px 0 10px;
  gap: 12px;
}
.up-info--left {flex:none;width:48px;padding-top:2px;}

.up-avatar-wrap {
  width: 48px;
  height: 48px;
  flex-shrink: 0;
  display: flex;
  justify-content: center;
  align-items: center;
}

.up-avatar {
  display: block;
  width: 100%;
  height: 100%;
  border-radius: 50%;
  background-color: var(--graph_weak);
}

.up-info--right {
  margin-left: 0;
  flex: 1;
  min-width: 0;
}

.up-info__detail {
  margin-bottom: 0;
}

.up-detail-top {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  height: 20px;
}

.up-name {
  flex: 1;
  min-width: 0;
  font-size: 15px;
  color: var(--text1);
  font-weight: 500;
  position: relative;
  white-space: nowrap;
  text-overflow: ellipsis;
  overflow: hidden;
  margin-right: 0;
  max-width: 100%;
  line-height: 20px;
}
.author-source-info {flex:none;display:grid;place-items:center;width:20px;height:20px;border:0;border-radius:4px;background:transparent;color:var(--text3);font-size:14px;cursor:pointer;}
.author-source-info:hover {background:var(--workbench-sidebar);color:var(--text2);}
.author-source-details {position:relative;flex:none;}
.author-source-info {list-style:none;}
.author-source-info::-webkit-details-marker {display:none;}
.author-source-details[open] .author-source-info {background:var(--workbench-sidebar);}
.author-source-popover {position:absolute;right:0;top:calc(100% + 8px);z-index:100;width:288px;max-width:calc(100vw - 32px);padding:12px 16px;border:1px solid var(--workbench-border);border-radius:8px;background:var(--workbench-raised);box-shadow:var(--workbench-whisper);}

.up-description {
  margin-top: 2px;
  font-size: 13px;
  line-height: 18px;
  height: 18px;
  color: var(--text3);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.up-info__btn-panel {
  clear: both;
  display: flex;
  margin-top: 6px;
  white-space: nowrap;
}

.up-info__btn-panel .default-btn {
  box-sizing: border-box;
  padding: 0;
  line-height: 28px;
  height: 28px;
  border-radius: 6px;
  font-size: 13px;
  display: flex;
  align-items: center;
  justify-content: center;
  /* cursor: pointer; */
  background: var(--graph_weak);
  position: relative;
  transition: background-color .18s, color .18s;
}

.follow-btn {
  width: 100%;
  min-width: 0;
  cursor: pointer;
}

.follow-btn.following {
  color: var(--text3);
  background-color: var(--graph_bg_thick);
}

.follow-btn.following:hover {
  background-color: var(--graph_bg_regular);
}

.follow-btn.not-follow {
  background: var(--brand_blue);
  color: var(--text_white);
}

.follow-btn.not-follow:hover {
  background: var(--brand_blue_hover);
}

.follow-btn .iconfont {
  font-size: 14px;
  margin-right: 2px;
}

.recommend-list {
  margin-top: 22px;
}
.recommend-item { margin: 0 -8px 10px; }
.recommend-empty { margin: 0; padding: 12px 0; color: #777a72; font-size: 13px; }

.rec-title {
  font-size: 15px;
  font-weight: 600;
  -webkit-font-smoothing: antialiased;
  color: var(--text1);
  display: flex;
  justify-content: space-between;
  margin-bottom: 12px;
  line-height: 20px;
}

.next-button {
  color: var(--text3);
  font-size: 13px;
  line-height: 16px;
  cursor: pointer;
  -webkit-user-select: none;
  -moz-user-select: none;
  -ms-user-select: none;
  user-select: none;
}

.next-button .txt {
  margin-right: 4px;
  vertical-align: middle;
}

.next-button .switch-button {
  margin: 0;
  display: inline-block;
  position: relative;
  width: 30px;
  height: 20px;
  outline: none;
  border-radius: 10px;
  box-sizing: border-box;
  cursor: pointer;
  transition: border-color 0.2s, background-color 0.2s;
  vertical-align: middle;
  background: var(--text3);
  border: 1px solid var(--text3);
}

.next-button .switch-button.on {
  background: var(--brand_blue);
  border: 1px solid var(--brand_blue);
}

.next-button .switch-button:after {
  content: "";
  position: absolute;
  top: 1px;
  left: 1px;
  border-radius: 100%;
  width: 16px;
  height: 16px;
  background-color: #fff;
  transition: all 0.2s;
}

.next-button .switch-button.on:after {
  left: 11px;
}

.split-line {
  width: 100%;
  height: 1px;
  background: var(--line_regular);
}

.rec-list {
  margin-top: 18px;
}

::v-deep .art-video-player {
  width: 100% !important;
}
@media (min-width: 1681px) {
  .video-info-container {
    height: 108px;
  }

  .up-info-container {
    height: 108px;
  }

  .video-info-container .video-title {
    font-size: 22px;
    line-height: 34px;
  }

  .up-name {
    font-size: 16px;
  }

  .up-description {
    font-size: 14px;
  }

}

/* 三连动画样式开始 */
.btn {
  width: 50px;
  height: 50px;
  /* background-color: #ff6699; */
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 30px;
  cursor: pointer;
  position: relative;
  user-select: none;
}

.progress-ring {
  position: absolute;
  width: 100%;
  height: 100%;
  pointer-events: none;
  display: none;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
}

/* 三连动画样式结束 */
</style>

<style>
.author-source-copy {margin:0;font:13px/1.7 var(--workbench-ui);color:var(--text2);overflow-wrap:anywhere;}
.operations-drawer.el-drawer { border-radius: 22px 0 0 22px; overflow: hidden; }
.operations-drawer .el-drawer__body { padding: 0; overflow: hidden; }
@media (max-width: 760px) { .operations-drawer.el-drawer { border-radius: 16px 0 0 16px; } }
</style>
