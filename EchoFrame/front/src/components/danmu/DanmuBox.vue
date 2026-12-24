<template>
  <div class="danmu-box" :class="{ 'is-open': isOpenDanmuBox }">
    <button type="button" class="box-header" :aria-expanded="isOpenDanmuBox"
      aria-controls="danmu-box-body" @click="isOpenDanmuBox = !isOpenDanmuBox">
      <span class="arrow" aria-hidden="true"><i class="iconfont icon-arrow-down"></i></span>
      <span class="title">弹幕列表</span>
    </button>
    <div class="box-body" id="danmu-box-body" :inert="!isOpenDanmuBox"
      :style="{ height: isOpenDanmuBox ? bodyHeight : '0px' }">
      <div class="danmu-content" :style="{ height: bodyHeight }">
        <div class="table-header">
          <button type="button" class="btn-time" @click="resort(sortType === 0 ? 1 : 0)">
            时间
            <span
              class="btn-icon"
              :style="sortType === 1 ? 'transform: rotate(180deg);' : ''"
            >
              <svg
                v-if="sortType === 0 || sortType === 1"
                t="1703521678193"
                class="icon"
                viewBox="0 0 1024 1024"
                version="1.1"
                xmlns="http://www.w3.org/2000/svg"
                p-id="4190"
                id="mx_n_1703521678194"
                width="100%"
                height="100%"
              >
                <path
                  d="M513.14147073 768.58829205c-12.66872461 0-24.8085135-5.09964346-33.67662059-14.14942196L70.7988117 337.4625982c-18.22977994-18.59794446-17.92753049-48.45304726 0.67202119-66.68121997 18.59794446-18.22656391 48.45465606-17.92753049 66.68121997 0.67202117l374.98941787 382.6147692L888.13089019 271.4533994c18.22656391-18.60116048 48.08005952-18.90501713 66.68121996-0.67202117 18.60116048 18.22977994 18.90180111 48.08327553 0.67202117 66.68121997L546.81809132 754.43887009C537.94998425 763.4886486 525.81180415 768.58829205 513.14147073 768.58829205z"
                  p-id="4191"
                ></path>
              </svg>
            </span>
          </button>
          <button type="button" class="btn-text" @click="resort(sortType === 2 ? 3 : 2)">
            弹幕内容
            <span
              class="btn-icon"
              :style="sortType === 3 ? 'transform: rotate(180deg);' : ''"
            >
              <svg
                v-if="sortType === 2 || sortType === 3"
                t="1703521678193"
                class="icon"
                viewBox="0 0 1024 1024"
                version="1.1"
                xmlns="http://www.w3.org/2000/svg"
                p-id="4190"
                id="mx_n_1703521678194"
                width="100%"
                height="100%"
              >
                <path
                  d="M513.14147073 768.58829205c-12.66872461 0-24.8085135-5.09964346-33.67662059-14.14942196L70.7988117 337.4625982c-18.22977994-18.59794446-17.92753049-48.45304726 0.67202119-66.68121997 18.59794446-18.22656391 48.45465606-17.92753049 66.68121997 0.67202117l374.98941787 382.6147692L888.13089019 271.4533994c18.22656391-18.60116048 48.08005952-18.90501713 66.68121996-0.67202117 18.60116048 18.22977994 18.90180111 48.08327553 0.67202117 66.68121997L546.81809132 754.43887009C537.94998425 763.4886486 525.81180415 768.58829205 513.14147073 768.58829205z"
                  p-id="4191"
                ></path>
              </svg>
            </span>
          </button>
        </div>
        <div class="table-body" :style="`height: ${boxHeight - 115}px;`">
          <ul class="dm-list">
            <li class="dm-item" v-for="item in visibleDanmu" :key="item.bulletId">
              <div class="dm-info-row" @dblclick="handleDblClick(item.time)">
                <span class="dm-info-time">{{
                  handleDuration(item.time)
                }}</span>
                <span class="dm-info-text" :title="item.text">{{
                  item.text
                }}</span>
                <FeedbackLikeButton v-if="isOpenDanmuBox && item.bulletId" :item-id="item.bulletId" source="DANMAKU" @click.stop @dblclick.stop />
                <span
                  class="dm-info-delete-btn"
                  v-if="user.userId != null && String(item.userId) === String(user.userId)"
                  @click.stop="deleteDanmu(item)"
                  @dblclick.stop
                  >删除</span
                >
              </div>
            </li>
          </ul>
        </div>
        <div class="table-footer">
          <button type="button" :disabled="page <= 1" @click="page--">上一页</button>
          <span>{{ page }} / {{ pages }}</span>
          <button type="button" :disabled="page >= pages" @click="page++">下一页</button>
          <!-- <div class="btn-history" @click="noOption">
            查看历史弹幕
            <!== 日历组件 ==>
          </div> -->
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import FeedbackLikeButton from "@/components/Comment/FeedbackLikeButton.vue";
import { useUserStore } from "@/store/user";
import { mapState } from "pinia";
import { handleDuration } from "@/lib/utils";

export default {
  name: "DanmuBox",
  components: { FeedbackLikeButton },
  data() {
    return {
      isOpenDanmuBox: false,
      page: 1,
    };
  },
  props: {
    // 盒子展开高度，绑定播放器高度
    boxHeight: {
      type: Number,
      default() {
        return 442;
      },
    },
    danmuList: {
      type: Array,
      default() {
        return [];
      },
    },
    sortType: {
      type: Number,
      default() {
        return 0;
      },
    },
  },
  computed: {
    bodyHeight() { return Math.max(0, this.boxHeight - 44) + "px"; },
    visibleDanmu() { return this.danmuList.slice((this.page - 1) * 20, this.page * 20); },
    pages() { return Math.max(1, Math.ceil(this.danmuList.length / 20)); },
    ...mapState(useUserStore, ["user"]),
  },
  methods: {
    // 秒转换分钟
    handleDuration(time) {
      return handleDuration(time);
    },
    // 双击弹幕跳转播放
    handleDblClick(time) {
      this.$emit("seek", time > 0.5 ? time - 0.5 : 0);
    },
    // 删除弹幕
    deleteDanmu(danmu) {
      this.$emit("del-danmu", danmu);
    },
    // 对弹幕排序
    resort(sortType) {
      this.page = 1;
      this.$emit("sort-danmu", sortType);
    },
  },
  watch: { pages(value) { this.page = Math.min(this.page, value); } },
};
</script>

<style scoped>
.danmu-box {
  width: 100%;
  margin-bottom: 18px;
  position: relative;
  min-height: 44px;
  border-radius: 6px;
  -webkit-user-select: none;
  -moz-user-select: none;
  -ms-user-select: none;
  user-select: none;
}

.box-header {
  border: 0;
  font: inherit;
  text-align: left;
  transition: color 140ms;
  background: var(--workbench-sidebar);
  border-radius: 6px;
  -webkit-box-sizing: border-box;
  box-sizing: border-box;
  color: var(--text1);
  cursor: pointer;
  height: 44px;
  position: relative;
  width: 100%;
}

.box-header,
.arrow {
  -webkit-box-align: center;
  -ms-flex-align: center;
  align-items: center;
  display: -webkit-box;
  display: -ms-flexbox;
  display: flex;
  vertical-align: middle;
}

.arrow {
  bottom: 0;
  height: 14px;
  margin: auto;
  position: absolute;
  right: 16px;
  top: 0;
}

.arrow .icon-arrow-down {
  transition: transform 220ms var(--workbench-ease);
  transform: rotate(0);
  font-weight: 600;
}

.is-open .arrow .icon-arrow-down {
  transform: rotate(180deg);
}

.title {
  font-size: 15px;
  font-weight: 500;
  height: 44px;
  line-height: 44px;
  padding: 0 10px 0 16px;
  position: relative;
}

.is-open .box-header {border-radius:6px 6px 0 0;}

.box-body {
  -webkit-box-sizing: border-box;
  box-sizing: border-box;
  overflow: hidden;
  transition: height 220ms var(--workbench-ease);
  border-radius: 0 0 8px 8px;
  width: 100%;
  background-color: var(--workbench-raised);
  position: relative;
}

.table-header {
  background-color: var(--workbench-raised);
  display: -webkit-box;
  display: -ms-flexbox;
  display: flex;
  overflow: hidden;
  position: relative;
  z-index: 1;
}

.btn-time,
.btn-text {
  background: transparent;
  border: 0;
  -webkit-box-sizing: border-box;
  box-sizing: border-box;
  color: var(--text2);
  fill: var(--text2);
  cursor: pointer;
  display: inline-block;
  font-size: 12px;
  height: 32px;
  line-height: 32px;
  padding: 0 6px;
  position: relative;
}

.btn-time {
  padding-left: 16px;
  padding-right: 0;
  text-align: left;
  width: 60px;
}

.btn-text {
  -webkit-box-flex: 1;
  -ms-flex: auto;
  flex: auto;
  text-align: left;
}

.btn-icon {
  display: inline-block;
  font-size: 0;
  height: 10px;
  line-height: 0;
  position: absolute;
  right: 5px;
  top: 11px;
  -webkit-transform-origin: center;
  transform-origin: center;
  width: 10px;
}

.table-body {
  position: relative;
  overflow-y: scroll;
  overflow-x: hidden;
  background-color: var(--workbench-raised);
}

.table-body::-webkit-scrollbar {
  width: 6px;
}

.table-body::-webkit-scrollbar-thumb {
  border-radius: 3px;
  background-color: var(--workbench-ring);
}

.dm-list {
  width: 100%;
}

ul {
  list-style: none;
  outline: none;
}

.dm-item {
  height: 24px;
}

.dm-info-row {
  color: var(--text2);
  cursor: pointer;
  display: -webkit-box;
  display: -ms-flexbox;
  display: flex;
  font-size: 12px;
  height: 24px;
  line-height: 24px;
  position: relative;
}

.dm-info-row > span {
  -webkit-box-sizing: border-box;
  box-sizing: border-box;
  display: inline-block;
  padding: 0 6px;
  pointer-events: none;
  vertical-align: top;
}

.dm-info-time {
  -webkit-box-flex: 0;
  -ms-flex: none;
  flex: none;
  overflow: hidden;
  padding-left: 16px !important;
  position: relative;
  text-align: left;
  width: 66px;
}

.dm-info-text {
  -webkit-box-flex: 1;
  color: var(--text2);
  -ms-flex: auto;
  flex: auto;
  overflow: hidden;
  pointer-events: auto !important;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.dm-info-date {
  -webkit-box-flex: 0;
  -ms-flex: none;
  flex: none;
  overflow: hidden;
  white-space: nowrap;
  width: 82px;
  padding-right: 0 !important;
}

.dm-info-row:hover .dm-info-date {
  display: none;
}

.dm-info-delete-btn {
  background: #fff;
  border: 1px solid var(--main-color);
  border-radius: 2px;
  color: var(--main-color);
  display: none !important;
  height: 20px;
  line-height: 20px;
  margin-left: 10px;
  pointer-events: auto !important;
  position: absolute;
  right: 10px;
  text-align: center;
  top: 1px;
  -webkit-transition: background-color 0.3s;
  transition: background-color 0.3s;
  width: 70px;
}

.dm-info-row:hover .dm-info-delete-btn {
  display: inline-block !important;
}

.dm-info-delete-btn:hover {
  background-color: var(--brand_blue);
  color: #fff;
}

.table-footer {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 16px;
  font-size: 12px;
  color: var(--text2);
  height: 31px;
  margin-top: 8px;
  position: relative;
  width: auto;
  z-index: 2;
}

.danmu-box .table-footer button {
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  cursor: pointer;
  padding: 4px;
}
.danmu-box .table-footer button:disabled {color:var(--text4);cursor:default;}
.dm-info-row .feedback-like {flex:none;white-space:nowrap;}
.dm-info-row {transition:background-color 140ms;}
.dm-info-row:hover {background:var(--line_light);}
.dm-info-row:hover .dm-info-time,
.box-header:is(:hover,:focus-visible),
.danmu-box .table-footer button:enabled:hover,
.table-header button:hover {
  color:var(--workbench-accent);
}

.btn-history {
  background-color: #f1f2f3;
  border-radius: 6px;
  color: var(--text2);
  cursor: pointer;
  height: 31px;
  line-height: 31px;
  text-align: center;
  width: 100%;
}
</style>