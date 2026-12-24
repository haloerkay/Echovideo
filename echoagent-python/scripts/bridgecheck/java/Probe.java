import com.orangecode.tianmu.agentbridge.*;
import com.orangecode.tianmu.config.JsonConfig;
import java.nio.file.*;
import java.util.*;
import java.time.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.http.converter.json.Jackson2ObjectMapperBuilder;
import com.zaxxer.hikari.HikariDataSource;
public class Probe {
    interface Run {void execute() throws Exception;}
    static void reject(String code,Run action)throws Exception{
        try{action.execute();throw new AssertionError("expected "+code);}catch(BridgeException e){if(!e.code().equals(code))throw e; System.out.println(e.status()+" "+e.code());}
    }
    public static void main(String[] args)throws Exception{
        var out=Files.createDirectories(Path.of(args[0]));
        var context=new org.springframework.context.annotation.AnnotationConfigApplicationContext(
            org.springframework.boot.autoconfigure.jackson.JacksonAutoConfiguration.class);
        var mapper = args[0].endsWith("_numeric") ? context.getBean(com.fasterxml.jackson.databind.ObjectMapper.class)
            : new JsonConfig().jacksonObjectMapper(context.getBean(Jackson2ObjectMapperBuilder.class));
        context.close();
        var day=LocalDate.now(ZoneId.of("Asia/Shanghai")).minusDays(1);
        var first=day.atStartOfDay(); var last=day.plusDays(1).atStartOfDay();
        var creds=new BusinessAuthentication.Principal("one","43");
        var cfg=new BridgeProperties("one",Set.of("1"),"Asia/Shanghai",10);
        String url="jdbc:mysql://127.0.0.1:"+Files.readString(Path.of("port")).strip()+"/bridgecheck?sslMode=REQUIRED";
        try(var unused=new HikariDataSource();
            var reader=new BusinessReadDatabase(unused,url,"reader",Files.readString(Path.of("readpw")))){
            var db=new JdbcTemplate(reader.source());
            System.out.println(db.queryForMap("SELECT CURRENT_USER(),@@session.time_zone"));
            var snapshot=new BusinessFeedbackSnapshot(db,cfg,mapper);
            var metrics=new BusinessMetrics(db,cfg);
            var analysis=new BusinessDanmakuAnalysis(db,cfg);
            var both=Set.of("COMMENT","DANMAKU");
            var requests=Map.of("both",new BusinessFeedbackSnapshot.Request(1001,first,last,both),
                "comments",new BusinessFeedbackSnapshot.Request(1001,first,last,Set.of("COMMENT")),
                "danmaku",new BusinessFeedbackSnapshot.Request(1001,first,last,Set.of("DANMAKU")),
                "empty",new BusinessFeedbackSnapshot.Request(1004,first,last,both),
                "paged",new BusinessFeedbackSnapshot.Request(1006,first,last,both),
                "all",new BusinessFeedbackSnapshot.Request(1001,LocalDateTime.of(1970,1,1,0,0),last,both));
            mapper.writeValue(out.resolve("requests.json").toFile(),requests);
            for(var entry:requests.entrySet()){
                try(var snap=snapshot.export(creds,entry.getValue())){
                    var target=out.resolve(entry.getKey()+".ndjson");
                    Files.copy(snap.file(),target,StandardCopyOption.REPLACE_EXISTING);
                    System.out.println(entry.getKey()+" bytes="+snap.bytes());
                }
            }
            mapper.writeValue(out.resolve("metrics.json").toFile(),List.of(
                metrics.query(creds,1001,day,"bullet_count"),metrics.query(creds,1001,day.minusDays(1),"bullet_count"),
                metrics.query(creds,1004,day,"bullet_count")));
            mapper.writeValue(out.resolve("analysis.json").toFile(),analysis.query(creds,1001,first,last));
            reject("FORBIDDEN",()->snapshot.export(creds,new BusinessFeedbackSnapshot.Request(1002,first,last,both)));
            reject("FORBIDDEN",()->snapshot.export(creds,new BusinessFeedbackSnapshot.Request(1003,first,last,both)));
            reject("FORBIDDEN",()->metrics.query(creds,1002,day,"bullet_count"));
            reject("INVALID_COMMENT_CONTEXT",()->snapshot.export(creds,new BusinessFeedbackSnapshot.Request(1005,first,last,both)));
            reject("INVALID_ANALYSIS_RANGE",()->snapshot.export(creds,new BusinessFeedbackSnapshot.Request(1001,first.minusDays(31),last,both)));
            if(args.length==2 && args[1].equals("serve")) ReadHttp.serve(mapper, metrics, analysis, snapshot);
        }
    }
}
