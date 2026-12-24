<template>
  <div class="relationFans">
    <div class="section-header">
      <h2 class="section-title">
        <span class="title-text">
          {{ $route.params.userId === user.userId ? "我" : "他" }}的粉丝
        </span>
        <span class="section-desc" v-if="!loading">{{ fansList.length }}</span>
      </h2>
    </div>
    <div
      class="users-grid"
      :aria-busy="loading"
      :style="
        fansList.length > 0
          ? ''
          : 'grid-template-columns: unset;justify-content: center'
      "
    >
      <template v-if="fansList.length">
        <UserCenterCardVue
          v-for="item in fansList"
          :item="item"
          :key="item.userId"
        ></UserCenterCardVue>
      </template>
      <el-empty v-else-if="!loading" description="暂无粉丝" />
    </div>
  </div>
</template>

<script>
import UserCenterCardVue from "@/components/UserCenterCard/UserCenterCard.vue";
import { fetchFansList } from "@/api/user";
import { ElMessage } from "element-plus";
import { useUserStore } from "@/store/user";
import { mapState } from "pinia";
export default {
  name: "UserFans",
  components: {
    UserCenterCardVue,
  },
  data() {
    return {
      loading: true,
      fansList: [],
    };
  },
  created() {
    this.getFansList();
  },
  computed: {
    ...mapState(useUserStore, ["user"]),
  },
  methods: {
    async getFansList() {
      try {
        const res = await fetchFansList(this.$route.params.userId);
        if (res.code === 200) {
          this.fansList = res.data;
        }
      } catch (error) {
        ElMessage.error(error);
      } finally {
        this.loading = false;
      }
    },
  },
};
</script>

<style scoped lang="scss">
.relationFans {
  padding: 0 60px;
  margin-top: 30px;
  .users-grid {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 20px;
    margin-top: 20px;
  }
}
</style>