<template>
  <div class="relationFollow">
    <div class="section-header">
      <h2 class="section-title">
        <span class="title-text">
          {{ $route.params.userId === user.userId ? "我" : "他" }}的关注
        </span>
        <span class="section-desc" v-if="!loading">{{ focusList.length }}</span>
      </h2>
    </div>
    <div
      class="users-grid"
      :aria-busy="loading"
      :style="
        focusList.length > 0
          ? ''
          : 'grid-template-columns: unset;justify-content: center'
      "
    >
      <template v-if="focusList.length">
        <UserCenterCardVue
          v-for="item in focusList"
          :item="item"
          :key="item.userId"
        ></UserCenterCardVue>
      </template>
      <el-empty v-else-if="!loading" description="暂无关注" />
    </div>
  </div>
</template>

<script>
import UserCenterCardVue from "@/components/UserCenterCard/UserCenterCard.vue";
import { fetchFocusList } from "@/api/user";
import { ElMessage } from "element-plus";
import { useUserStore } from "@/store/user";
import { mapState } from "pinia";
export default {
  name: "UserFollow",
  components: {
    UserCenterCardVue,
  },
  data() {
    return {
      loading: true,
      focusList: [],
    };
  },
  created() {
    this.getFocusList();
  },
  computed: {
    ...mapState(useUserStore, ["user"]),
  },
  methods: {
    async getFocusList() {
      try {
        const res = await fetchFocusList(this.$route.params.userId);
        if (res.code === 200) {
          this.focusList = res.data;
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
.relationFollow {
  padding: 0 60px;
  margin-top: 30px;
  .users-grid {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 20px;
  }
}
</style>