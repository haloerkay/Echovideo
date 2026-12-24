<template>
  <div class="user-home">
    <!-- 主内容区 -->
    <div class="main-content">
      <div class="video-content">
        <!-- 点赞视频 -->
        <div class="video-section">
          <div class="section-header">
            <h2 class="section-title">
              <span class="title-text">{{ $route.params.userId === user.userId ? "我" : "他" }}点赞的视频</span>
              <span class="section-desc" v-if="!likeVideoLoading">{{ likeVideoList.length }}</span>
            </h2>
          </div>

          <div
            class="video-list"
            :style="
              likeVideoList.length === 0
                ? 'grid-template-columns: unset;justify-content: center;'
                : ''
            "
          >
            <VideoCard
              v-for="item in likeVideoList"
              :key="item.videoId"
              :item="item"
              :isLoading="likeVideoLoading"
            ></VideoCard>

            <el-empty
              v-if="likeVideoList.length === 0 && !likeVideoLoading"
              description="暂无视频"
            />
          </div>
        </div>

        <!-- 投币视频 -->
        <div class="video-section">
          <div class="section-header">
            <h2 class="section-title">
              <span class="title-text">{{ $route.params.userId === user.userId ? "我" : "他" }}投币的视频</span>
              <span class="section-desc" v-if="!coinVideoLoading">{{ coinVideoList.length }}</span>
            </h2>
          </div>

          <div
            class="video-list"
            :style="
              coinVideoList.length === 0
                ? 'grid-template-columns: unset;justify-content: center;'
                : ''
            "
          >
            <VideoCard
              v-for="item in coinVideoList"
              :key="item.videoId"
              :item="item"
              :isLoading="coinVideoLoading"
            ></VideoCard>

            <el-empty
              v-if="coinVideoList.length === 0 && !coinVideoLoading"
              description="暂无视频"
            />
          </div>
        </div>
      </div>

      <!-- 右侧边栏 -->
      <div class="right-sidebar">
        <div class="profile-details">
          <div class="user-info">
            <div class="header-section">个人资料</div>
            <div class="user-id">
              <span class="id-label">UID</span>
              <span>{{ $route.params.userId }}</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import VideoCard from "@/components/VideoCard/VideoCard.vue";
import { ElMessage } from "element-plus";
import { fetchLikeVideoList, fetchCoinVideoList } from "@/api/video";
import { useUserStore } from "@/store/user";
import { mapState } from "pinia";
export default {
  name: "UserHome",
  components: {
    VideoCard,
  },
  data() {
    return {
      likeVideoList: [],
      likeVideoLoading: true,
      coinVideoList: [],
      coinVideoLoading: true,
    };
  },
  computed: {
    ...mapState(useUserStore, ["user"]),
  },
  methods: {
    async getLikeVideoList() {
      try {
        const res = await fetchLikeVideoList(this.$route.params.userId);
        if (res.code === 200) {
          this.likeVideoList = res.data;
          this.likeVideoLoading = false;
        }
      } catch (error) {
        ElMessage.error(error);
      }
    },
    async getCoinVideoList() {
      try {
        const res = await fetchCoinVideoList(this.$route.params.userId);
        if (res.code === 200) {
          this.coinVideoList = res.data;
          this.coinVideoLoading = false;
        }
      } catch (error) {
        ElMessage.error(error);
      }
    },
  },

  created() {
    this.getLikeVideoList();
    this.getCoinVideoList();
  },
};
</script>

<style scoped>
/* 主内容区 */
.main-content {
  margin-top: 30px;
  display: flex;
  padding: 0 60px;
}

/* 视频管理区 */
.video-content {
  flex: 1;
}
.video-section {
  padding-bottom: 14px;

  margin-bottom: 24px;
}

/* 右侧边栏 */
.right-sidebar {
  width: 240px;
  margin-left: 20px;
}

.profile-details {
  padding-left: 18px;
  font-variant-numeric: tabular-nums;
}
.header-section {
  margin-bottom: 15px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  color: var(--v_text1);
  font: 500 16px/30px var(--home-title);
}

.user-id {
  font-size: 14px;
  color: #666;
  display: flex;
  align-items: center;
}

.id-label {
  margin-right: 8px;
  font-size: 12px;
  letter-spacing: .04em;
}
</style>