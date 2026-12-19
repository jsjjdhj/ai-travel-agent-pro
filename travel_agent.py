import os
import re
from datetime import datetime, timedelta
from textwrap import dedent

import streamlit as st
from icalendar import Calendar, Event
from openai import OpenAI

DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEEPSEEK_MODEL = "deepseek-flash"


def generate_ics_content(plan_text:str, start_date: datetime = None) -> bytes:
    """
        Generate an ICS calendar file from a travel itinerary text.

        Args:
            plan_text: The travel itinerary text
            start_date: Optional start date for the itinerary (defaults to today)

        Returns:
            bytes: The ICS file content as bytes
        """
    cal = Calendar()
    cal.add('prodid','-//AI Travel Planner//github.com//' )
    cal.add('version', '2.0')

    if start_date is None:
        start_date = datetime.today()

    # Split the plan into days
    day_pattern = re.compile(r'Day (\d+)[:\s]+(.*?)(?=Day \d+|$)', re.DOTALL)
    days = day_pattern.findall(plan_text)

    if not days: # If no day pattern found, create a single all-day event with the entire content
        event = Event()
        event.add('summary', "Travel Itinerary")
        event.add('description', plan_text)
        event.add('dtstart', start_date.date())
        event.add('dtend', start_date.date())
        event.add("dtstamp", datetime.now())
        cal.add_component(event)
    else:
        # Process each day
        for day_num, day_content in days:
            day_num = int(day_num)
            current_date = start_date + timedelta(days=day_num - 1)

            # Create a single event for the entire day
            event = Event()
            event.add('summary', f"Day {day_num} Itinerary")
            event.add('description', day_content.strip())

            # Make it an all-day event
            event.add('dtstart', current_date.date())
            event.add('dtend', current_date.date())
            event.add("dtstamp", datetime.now())
            cal.add_component(event)

    return cal.to_ical()


def extract_sources(message) -> list:
    sources = []
    for annotation in getattr(message, "annotations", None) or []:
        citation = annotation.get("url_citation") if isinstance(annotation, dict) else getattr(annotation, "url_citation", None)
        if not citation:
            continue
        url = citation.get("url") if isinstance(citation, dict) else getattr(citation, "url", None)
        title = citation.get("title") if isinstance(citation, dict) else getattr(citation, "title", None)
        if url and url not in [source_url for _, source_url in sources]:
            sources.append((title or url, url))
    return sources


def run_researcher(client: OpenAI, destination: str, num_days: int):
    response = client.chat.completions.create(
        model=DEEPSEEK_MODEL,
        messages=[
            {
                "role": "system",
                "content": dedent(
                    """\
                    You are a world-class travel researcher. Given a travel destination and the number of days the user wants to travel for,
                    use web search to research relevant travel activities, dining options and accommodations.
                    Search for current, practical information and return the 10 most relevant findings, with sources.
                    """
                ),
            },
            {
                "role": "user",
                "content": f"Research {destination} for a {num_days} day trip",
            },
        ],
        tools=[{"type": "deepseek_web_search"}],
    )
    message = response.choices[0].message
    return message.content, extract_sources(message)


def run_planner(client: OpenAI, destination: str, num_days: int, research_results: str) -> str:
    response = client.chat.completions.create(
        model=DEEPSEEK_MODEL,
        messages=[
            {
                "role": "system",
                "content": dedent(
                    """\
                    You are a senior travel planner. Given a travel destination, the number of days the user wants to travel for, and a list of research results,
                    your goal is to generate a draft itinerary that meets the user's needs and preferences.
                    Ensure the itinerary is well-structured, informative, and engaging.
                    Provide a nuanced and balanced itinerary, quoting facts where possible.
                    Never make up facts or plagiarize. Always provide proper attribution.
                    Structure the itinerary day by day as "Day 1:", "Day 2:", and so on.
                    """
                ),
            },
            {
                "role": "user",
                "content": dedent(
                    f"""\
                    Destination: {destination}
                    Duration: {num_days} days
                    Research Results: {research_results}

                    Please create a detailed itinerary based on this research.
                    """
                ),
            },
        ],
    )
    return response.choices[0].message.content


# Set up the Streamlit app
st.title("AI Travel Planner ")
st.caption("Plan your next adventure with AI Travel Planner by researching and planning a personalized itinerary on autopilot using DeepSeek V4.1 Flash")

# Initialize session state to store the generated itinerary
if 'itinerary' not in st.session_state:
    st.session_state.itinerary = None

# Get DeepSeek API key from user (or the DEEPSEEK_API_KEY environment variable)
deepseek_api_key = st.text_input(
    "Enter DeepSeek API Key to access deepseek-flash",
    type="password",
    value=os.getenv("DEEPSEEK_API_KEY", ""),
)

if deepseek_api_key:
    client = OpenAI(api_key=deepseek_api_key, base_url=DEEPSEEK_BASE_URL)

    # Input fields for the user's destination and the number of days they want to travel for
    destination = st.text_input("Where do you want to go?")
    num_days = st.number_input("How many days do you want to travel for?", min_value=1, max_value=30, value=7)

    col1, col2 = st.columns(2)

    with col1:
        if st.button("Generate Itinerary"):
            if not destination:
                st.warning("Please enter a destination.")
            else:
                try:
                    with st.spinner("Researching your destination..."):
                        research_results, research_sources = run_researcher(client, destination, int(num_days))
                        st.write(" Research completed")
                        if research_sources:
                            with st.expander(f"Research sources ({len(research_sources)})"):
                                for title, url in research_sources:
                                    st.markdown(f"- [{title}]({url})")

                    with st.spinner("Creating your personalized itinerary..."):
                        itinerary = run_planner(client, destination, int(num_days), research_results)
                        st.session_state.itinerary = itinerary
                        st.write(itinerary)
                except Exception as e:
                    st.error(f"Failed to generate itinerary: {e}")

    # Only show download button if there's an itinerary
    with col2:
        if st.session_state.itinerary:
            # Generate the ICS file
            ics_content = generate_ics_content(st.session_state.itinerary)

            # Provide the file for download
            st.download_button(
                label="Download Itinerary as Calendar (.ics)",
                data=ics_content,
                file_name="travel_itinerary.ics",
                mime="text/calendar"
            )
