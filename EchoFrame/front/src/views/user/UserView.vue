<template>
  <div class="space">
    <HeaderBar :isFixHeaderBar="true"></HeaderBar>
    <div class="container">
      <!-- 头部横幅 -->
      <div class="banner">
        <div class="banner-content">
          <div class="banner-left">
            <VAvatar :img="userInfo.avatar" :size="64"></VAvatar>

            <div class="user-info" :title="userInfo.description">
              <h1>{{ userInfo.nickname }}</h1>
              <p>
                {{
                  userInfo.description
                    ? userInfo.description
                    : "这个人很懒，什么也没写"
                }}
              </p>
            </div>
          </div>
          <div class="banner-right" v-if="user.userId !== $route.params.userId">
            <button
              class="btn btn-primary action-btn"
              :class="{ gray: userInfo.follow === 1 || userInfo.follow === 2 }"
              @click="handleFocus"
            >
              {{ focusText }}
            </button>
          </div>
        </div>
      </div>

      <nav class="nav" aria-label="个人空间">
        <div class="nav-links">
          <router-link class="nav-item" :to="spacePath">
            <i class="iconfont icon-zhuye" aria-hidden="true"></i>主页
          </router-link>
          <router-link class="nav-item" :to="spacePath + '/upload'">
            <i class="iconfont icon-tougao" aria-hidden="true"></i>投稿
          </router-link>
          <router-link class="nav-item" :to="spacePath + '/favlist'">
            <i class="iconfont icon-user-sky-shoucang" aria-hidden="true"></i>收藏
          </router-link>
        </div>
        <div class="user-stats">
          <router-link class="stat-item" :to="spacePath + '/relation/follow'">
            <span class="stat-label">关注数</span>
            <span class="stat-value">{{ handleNum(userInfo.following) }}</span>
          </router-link>
          <router-link class="stat-item" :to="spacePath + '/relation/fans'">
            <span class="stat-label">粉丝数</span>
            <span class="stat-value">{{ handleNum(userInfo.followers) }}</span>
          </router-link>
        </div>
      </nav>
      <router-view></router-view>
    </div>
  </div>
</template>
<script>
import HeaderBar from "@/components/headerBar/HeaderBar.vue";
import VAvatar from "@/components/avatar/VAvatar.vue";
import { useUserStore } from "@/store/user";
import { mapState, mapActions } from "pinia";
import { fetchUserInfo } from "@/api/user";
import { ElMessage } from "element-plus";
import { handleNum } from "@/lib/utils.js";
export default {
  name: "UserView",
  components: {
    HeaderBar,
    VAvatar,
  },
  data() {
    return {
      userInfo: {},
    };
  },
  computed: {
    ...mapState(useUserStore, ["user", "isLogin"]),
    spacePath() {
      return `/user/${this.$route.params.userId}`;
    },
    focusText() {
      if (this.userInfo.follow === 2) {
        return "已互粉";
      }
      if (this.userInfo.follow === 1) {
        return "已关注";
      }
      return "+ 关注";
    },
  },
  created() {
    this.getUserInfo();
  },
  methods: {
    ...mapActions(useUserStore, ["handleFocusAction"]),
    // 获取用户信息
    async getUserInfo() {
      try {
        const res = await fetchUserInfo(
          this.user.userId,
          this.$route.params.userId
        );
        if (res.code === 200) {
          this.userInfo = res.data;
        }
      } catch (error) {
        ElMessage.error(error);
      }
    },
    // 转换大于1w的数字
    handleNum(num) {
      return handleNum(num);
    },
    // 处理关注和取消关注
    async handleFocus() {
      if (!this.isLogin) {
        return ElMessage.warning("请先登录");
      }
      const res = await this.handleFocusAction(
        this.user.userId,
        this.$route.params.userId,
        this.userInfo.follow
      );
      if (res && res.code === 200) {
        this.getUserInfo();
      }
    },
  },
};
</script>
<style scoped>
.container {
  margin: 0 auto;
  padding: 64px 0px 0px;
}

/* 头部横幅 */
.banner {
  width: 100%;
  height: 200px;
  background-image: url("@/assets/img/morning.svg");
  background-repeat: no-repeat;
  background-size: cover;
  background-position: center 54%;
  position: relative;
  overflow: hidden;
  display: flex;
  align-items: flex-end;
}
.banner::before {
  content: "";
  position: absolute;
  top: 0;
  left: 0;
  width: 100%;
  height: 100%;
  background: linear-gradient(90deg, rgba(21,41,36,.32), transparent 42%), linear-gradient(0deg, rgba(21,41,36,.16),transparent 50%);
  z-index: 1;
}
.banner-content {
  position: relative;
  z-index: 2;
  color: white;
  padding: 0 60px 20px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  width: 100%;
}

.banner-left {
  display: flex;
  align-items: center;
  min-width: 0;
  gap: 16px;
}
.banner-left > :first-child, .banner-right { flex: none; }
.banner-right {display:flex;}
.user-info {
  min-width: 0;
  margin-right: 20px;
  text-shadow: 0 1px 4px rgba(0, 0, 0, .32);
}
.user-info h1, .user-info p {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.user-info h1 {
  font: 500 24px/1.3 var(--home-title);
  margin-bottom: 5px;
}
.user-info p {font-size:14px;opacity:.92;}
.action-btn {
  width: 120px;
  padding: 8px 16px;
  border: 0;
  border-radius: 8px;
  background: var(--workbench-accent);
  color: white;
  font-size: 14px;
  cursor: pointer;
  transition: filter 160ms, transform 160ms var(--workbench-ease);
}
.action-btn.gray {background: rgba(24,46,39,.72);}
.action-btn:hover {filter: brightness(1.06);}

.nav {
  display: flex;
  justify-content: space-between;
  align-items: stretch;
  position: sticky;
  top: 63px;
  z-index: 10;
  background: var(--workbench-raised);
  padding: 0 60px;
}
.nav-links {
  --tab-width: 50px;
  --gap: 26px;
  display: flex;
  position: relative;
  gap: var(--gap);
}
.nav-item {
  display: flex;
  width: var(--tab-width);
  gap: 5px;
  align-items: center;
  justify-content: center;
  font-size: 14px;
  color: var(--text2);
}
.nav-item, .stat-item {text-decoration: none;}
.user-stats {
  display: flex;
  gap: 32px;
  padding: 15px 0;
  text-align: center;
}
.stat-item {font-size:13px;line-height:1.6;}
.stat-label {font-size:12px;color:var(--text2);}
.stat-value {
  display: block;
  font-size: 15px;
  line-height: 22px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
  color:var(--text1);
}
.nav-item, .stat-item span {transition:color 150ms;}
.nav-item:is(:hover,:focus-visible,[aria-current]),
.stat-item:is(:hover,:focus-visible,[aria-current]) span {color:var(--main-color);}

/* Keep one underline in place while the content route changes. */
.nav-links::after {
  content: "";
  position: absolute;
  left: 4px;
  bottom: 0;
  width: calc(var(--tab-width) - 8px);
  height: 2px;
  border-radius: 2px;
  background: var(--main-color);
  opacity: 0;
  transform: translateX(calc(var(--index, 0) * (var(--tab-width) + var(--gap))));
  transition: transform 220ms var(--workbench-ease), opacity 130ms;
}
.nav-links:has([aria-current])::after {opacity: 1;}
.nav-links:has(:nth-child(2)[aria-current]) {--index: 1;}
.nav-links:has(:nth-child(3)[aria-current]) {--index: 2;}

.container :deep(.section-header) {
  display: flex;
  align-items: center;
  margin-bottom: 15px;
}
.container :deep(.section-title) {
  display: flex;
  align-items: baseline;
  gap: 6px;
  font: 500 19px/30px var(--home-title);
  color: var(--v_text1);
}
.container :deep(.section-desc) {
  font: 400 14px/20px var(--home-ui);
  font-variant-numeric: tabular-nums;
  color: var(--v_text2);
}
.container :deep(.section-desc)::before {content: "·"; margin-right: 5px;}
.container :deep(.video-content) {min-width:0;}
.container :deep(.video-list) {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 20px;
}
@media (prefers-reduced-motion: no-preference) {
  .action-btn:active {transform: scale(.98);}
  .container :deep(.section-header),
  .container :deep(.user-card) {animation: space-enter 180ms var(--workbench-ease) backwards;}
}
@keyframes space-enter {
  from {opacity:0; translate:0 3px;}
  to {opacity:1; translate:0 0;}
}
</style>
