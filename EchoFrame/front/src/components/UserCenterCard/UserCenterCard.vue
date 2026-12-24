<template>
  <a class="user-card" :href="$router.resolve(`/user/${item.userId}`).href">
    <VAvatar :img="item.avatar" :size="80" />
    <div class="user-info">
      <div class="user-name" :title="item.nickname">{{ item.nickname }}</div>
      <div class="user-desc" :title="item.description">
        {{ item.description || "这个人很懒，什么也没写" }}
      </div>
    </div>
  </a>
</template>

<script>
import VAvatar from "@/components/avatar/VAvatar.vue";

export default {
  name: "UserCenterCard",
  components: { VAvatar },
  props: {
    item: {
      type: Object,
      default: () => {},
    },
  },
};
</script>

<style scoped>
.user-card {
  display: flex;
  align-items: center;
  gap: 16px;
  min-width: 0;
  padding: 15px;
  background-color: transparent;
  border-radius: 10px;
  text-decoration: none;
}
.user-card:is(:hover,:focus-visible) {background-color:var(--workbench-raised);}
.user-card .v-avatar {flex: none;}
.user-info {min-width: 0;}
.user-name, .user-desc {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.user-name {
  font: 500 17px/24px var(--home-title);
  color: var(--text1);
  transition: color 160ms;
}
.user-desc {
  margin-top: 6px;
  font-size: 14px;
  color:var(--text2);
}
.user-card:is(:hover,:focus-visible) .user-name {color: var(--main-color);}
@media (prefers-reduced-motion: no-preference) and (hover:hover) {
  .user-card .v-avatar {transition: transform 220ms var(--workbench-ease);}
  .user-card:hover .v-avatar {transform: scale(1.025);}
}
</style>
