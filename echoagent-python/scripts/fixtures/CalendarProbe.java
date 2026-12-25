import com.tianmu.agent.preparation.TaskTimeText;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.time.LocalDate;
import java.util.regex.Pattern;

/** Check the unmodified Java planner's calendar interpretation on stdin cases. */
public final class CalendarProbe {
    private static final Pattern DATE = Pattern.compile("[0-9]{4}-[0-9]{2}-[0-9]{2}");

    public static void main(String[] args) throws Exception {
        var today = LocalDate.parse(args[0]);
        try (var reader = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8))) {
            for (String line; (line = reader.readLine()) != null;) {
                try {
                    var weekday = TaskTimeText.currentWeekDay(line, today);
                    var normalized = weekday.isPresent() ? weekday.get().toString()
                            : TaskTimeText.normalize(line, today);
                    var days = DATE.matcher(normalized).results().map(m -> m.group()).toList();
                    System.out.println(days.isEmpty() ? "NO_DATE" : String.join(",", days));
                } catch (IllegalArgumentException | java.time.DateTimeException rejected) {
                    System.out.println("REJECTED");
                }
            }
        }
    }
}
