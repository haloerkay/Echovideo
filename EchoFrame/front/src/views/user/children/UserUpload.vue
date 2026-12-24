<template>
  <div class="user-upload">
    <!-- 主内容区 -->
    <div class="main-content">
      <div class="video-content">
        <div class="video-section">
          <div class="section-header">
            <h2 class="section-title">
              <span class="title-text">
                {{ $route.params.userId === user.userId ? "我" : "他" }}的视频
              </span>
              <span class="section-desc" v-if="!submitVideoLoading">{{ submitVideoList.length }}</span>
            </h2>
          </div>

          <div
            class="video-list"
            :style="
              submitVideoList.length === 0
                ? 'grid-template-columns: unset;justify-content: center;'
                : ''
            "
          >
            <VideoCard
              v-for="item in submitVideoList"
              :key="item.videoId"
              :item="item"
              :isLoading="submitVideoLoading"
            ></VideoCard>

            <el-empty
              v-if="submitVideoList.length === 0 && !submitVideoLoading"
              description="暂无视频"
            />
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import VideoCard from "@/components/VideoCard/VideoCard.vue";
import { ElMessage } from "element-plus";
import { fetchSbmVideoList } from "@/api/video";
import { useUserStore } from "@/store/user";
import { mapState } from "pinia";
export default {
  name: "UserHome",
  components: {
    VideoCard,
  },
  data() {
    return {
      submitVideoList: [],
      submitVideoLoading: true,
    };
  },
  computed: {
    ...mapState(useUserStore, ["user"]),
  },
  methods: {
    async getSubmitVideoList() {
      try {
        const res = await fetchSbmVideoList(this.$route.params.userId);
        if (res.code === 200) {
          this.submitVideoList = res.data;
          this.submitVideoLoading = false;
        }
      } catch (error) {
        ElMessage.error(error);
      }
    },
  },

  created() {
    this.getSubmitVideoList();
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
  padding-bottom: 24px;
  margin-bottom: 24px;
}
</style>