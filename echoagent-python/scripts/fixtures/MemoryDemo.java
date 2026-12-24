package fixture;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.tianmu.agent.AgentApplication;
import com.tianmu.agent.memory.MemoryConsolidation.Source;
import com.tianmu.agent.memory.MemoryModelPort;
import com.tianmu.agent.query.VideoPagePort;
import com.tianmu.agent.runtime.control.CallControl;
import org.springframework.boot.SpringApplication;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Profile;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;
import java.util.List;
import java.util.Map;

/** Test-only launcher outside the upstream source tree. No model requests. */
@RestController
@Profile("demo & persistent & !deepseek & !business")
public class MemoryDemo {
    public static void main(String[] args) {
        SpringApplication.run(new Class<?>[]{AgentApplication.class, MemoryDemo.class}, args);
    }

    @GetMapping("/round7-memory-fixture")
    public String marker() {
        return "school-fixture-v1";
    }

    // DemoAdapters supplies identity grants but no page lookup for source revalidation.
    @Bean
    VideoPagePort fixturePages() {
        return (video, owner) -> {
            boolean granted = (owner.userId().equals("alice") && video == 1001)
                    || (owner.userId().equals("bob") && video == 1002);
            if (!owner.tenantId().equals("demo") || !granted || !owner.readableVideoIds().contains(video)) {
                return null;
            }
            return new VideoPagePort.Page(Long.toString(video), "演示视频", 31000);
        };
    }

    @Bean
    MemoryModelPort schoolFixture(ObjectMapper mapper) {
        return new MemoryModelPort() {
            public String version() { return marker(); }

            public JsonNode evaluate(String prompt, Map<String, ?> data, int tokens, CallControl control) {
                control.beforeDispatch();
                var result = mapper.createObjectNode().put("complete", true).put("overflow", false);
                result.set("processed_message_ids", mapper.valueToTree(data.get("new_message_ids")));
                var candidates = result.putArray("candidates");
                for (Object message : (List<?>) data.get("messages")) {
                    Source source = (Source) message;
                    if (!source.role().equals("USER") || !source.messageId().equals(data.get("new_message_id"))) {
                        continue;
                    }
                    String school = switch (source.text()) {
                        case "请记住，我来自天津大学" -> "天津大学";
                        case "请记住，我现在转到南开大学了" -> "南开大学";
                        default -> null;
                    };
                    if (school != null) {
                        candidates.addObject().put("kind", "PROFILE").put("attribute", "school")
                            .put("qualifier", "").put("value", school).put("text", source.text().substring(4))
                            .put("topic", "").putArray("support").addObject()
                            .put("message_id", source.messageId()).put("quote", source.text());
                    }
                }
                return result;
            }
        };
    }
}
