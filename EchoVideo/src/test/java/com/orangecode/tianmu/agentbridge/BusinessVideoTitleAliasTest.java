package com.orangecode.tianmu.agentbridge;

import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class BusinessVideoTitleAliasTest {
    @Test void matchesQuantifiedActionsIncludingChineseNumbers(){
        var match=new VideoTitleSearch("摔100次测露营灯");
        assertEquals(VideoTitleSearch.NORMALIZED,match.rank("摔一百次，露营灯还能亮吗"));
        assertEquals(VideoTitleSearch.NO_MATCH,match.rank("露营灯摔了五十次"));
    }
    @Test void shortenedChineseAndEpisodeNumbersStayInOrder(){
        var match=new VideoTitleSearch("海豹第三集");
        assertEquals(VideoTitleSearch.NORMALIZED,match.rank("海岛纹豹纪录片，第3集幕后花絮"));
        assertEquals(VideoTitleSearch.NO_MATCH,match.rank("海岛纹豹纪录片，第4集幕后花絮"));
        assertEquals(VideoTitleSearch.NO_MATCH,match.rank("斑豹与海岛生物，第3集"));
    }
    @Test void widenedModelVersionsAndBrandTermsWorkWithoutAliases(){
        var model=new VideoTitleSearch("Z74");
        assertEquals(VideoTitleSearch.NORMALIZED,model.rank("轻量随身 Z7 Mark IV 深度体验"));
        assertEquals(VideoTitleSearch.NO_MATCH,model.rank("轻量随身 Z7 Mark III 深度体验"));
        var brand=new VideoTitleSearch("Orbita 户外投影");
        assertEquals(VideoTitleSearch.LOOSE,brand.rank("Orbita Pro 野营实拍"));
        assertEquals(VideoTitleSearch.NORMALIZED,brand.rank("Orbita Pro，户外便携投影"));
        assertEquals(VideoTitleSearch.LITERAL,brand.rank("Orbita 户外投影"));
        assertEquals(VideoTitleSearch.NO_MATCH,new VideoTitleSearch("半夜突然打不开").rank("织物清理教程"));
    }
    @Test void stage7aModelGenerationAndMultiTermOrderingMatchAccurately(){
        String canon="30000元内的最强水桶机？佳能R5 Mark II评测！";
        String mbp="真的需要摸吗？MacBook Pro PROLED XDR上手";
        String fold="折1万次，会坏吗？iPhone Duo深度评测";
        String iphone="选哪个？iPhone 18 Pro&Duo深度上手";
        String huajiao="花椒小煎鸡 | 绝对不能错过的江湖菜！";

        assertEquals(VideoTitleSearch.NORMALIZED,new VideoTitleSearch("佳能R5二代").rank(canon));
        assertEquals(VideoTitleSearch.NORMALIZED,new VideoTitleSearch("红警第一集").rank("【鲍里斯：红色利刃】红色警戒电影级AI短片 第一集 坐标"));
        assertEquals(VideoTitleSearch.NO_MATCH,new VideoTitleSearch("红警第一集").rank("【鲍里斯：红色利刃】红色警戒电影级AI短片第二集"));

        var mbpTouch=new VideoTitleSearch("触屏MacBook Pro");
        assertEquals(VideoTitleSearch.NORMALIZED,mbpTouch.rank(mbp));
        assertTrue(mbpTouch.rank(iphone)<VideoTitleSearch.NORMALIZED);

        var iphone18=new VideoTitleSearch("iPhone 18 Pro");
        assertEquals(VideoTitleSearch.LITERAL,iphone18.rank(iphone));
        assertTrue(iphone18.rank(mbp)<VideoTitleSearch.NORMALIZED);
        assertTrue(iphone18.rank(fold)<VideoTitleSearch.NORMALIZED);

        var duo=new VideoTitleSearch("iPhone Duo评测");
        assertEquals(VideoTitleSearch.NORMALIZED,duo.rank(fold));
        assertTrue(duo.rank(iphone)<VideoTitleSearch.NORMALIZED);

        var combo=new VideoTitleSearch("iPhone 18 Pro和Duo对比");
        assertEquals(VideoTitleSearch.NORMALIZED,combo.rank(iphone));
        assertTrue(combo.rank(fold)<VideoTitleSearch.NORMALIZED);

        assertEquals(VideoTitleSearch.NORMALIZED,new VideoTitleSearch("江湖菜小煎鸡").rank(huajiao));
        assertTrue(iphone18.matchScore(iphone)>iphone18.matchScore(mbp));
    }
    @Test void stage8aSplitsEpisodeUnitAfterNumeralsWithoutHurtingExistingQueries(){
        String boris1="【鲍里斯：红色利刃】红色警戒电影级AI短片 第一集 坐标";
        String boris2="【鲍里斯：红色利刃】红色警戒电影级AI短片第二集";
        assertEquals(VideoTitleSearch.NORMALIZED,new VideoTitleSearch("红警第一集坐标那期").rank(boris1));
        assertEquals(VideoTitleSearch.NORMALIZED,new VideoTitleSearch("红警第一集坐标").rank(boris1));
        assertEquals(VideoTitleSearch.NO_MATCH,new VideoTitleSearch("红警第一集坐标那期").rank(boris2));
        assertEquals(VideoTitleSearch.LITERAL,new VideoTitleSearch("第一集").rank(boris1));
        assertEquals(VideoTitleSearch.NORMALIZED,new VideoTitleSearch("第一集").normalizedRank(boris1));
        assertEquals(VideoTitleSearch.NORMALIZED,new VideoTitleSearch("第10期").rank("户外实测 第十期 坐标"));
        assertEquals(VideoTitleSearch.NO_MATCH,new VideoTitleSearch("100 集市").rank("第100集 市集"));
    }
}
