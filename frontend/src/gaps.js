/** Drop review topics that belong to other lessons only: older plans kept them after the lesson was changed. */
export function dropOtherLessonsGaps(profile, syllabus, lessonId) {
  let text = String(profile?.learning_gap || "");
  if (!text || !syllabus.some((item) => item.lesson_id === lessonId)) return profile;
  const topics = (item) => [...(item.common_misconceptions || []), ...(item.prerequisite_concepts || [])];
  const own = new Set(syllabus.filter((item) => item.lesson_id === lessonId).flatMap(topics));
  const foreign = syllabus.flatMap(topics).filter((topic) => !own.has(topic)).sort((a, b) => b.length - a.length);
  for (const topic of foreign) {
    // Whole entries only, never a part of what the teacher typed.
    text = `; ${text}; `.replace(`; ${topic}; `, "; ").replace(/^; /, "").replace(/; $/, "");
  }
  return text === profile.learning_gap ? profile : { ...profile, learning_gap: text };
}
