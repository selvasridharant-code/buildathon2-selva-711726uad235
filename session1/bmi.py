import streamlit as st

st.title("💪 BMI Calculator")
st.write("Find out your Body Mass Index in seconds.")
name = st.text_input("Your name")
col1, col2 = st.columns(2)
height_cm = col1.number_input("Height (cm)", min_value=100, max_value=250, value=170)
weight_kg = col2.number_input("Weight (kg)", min_value=20, max_value=200, value=65)
if st.button("Calculate my BMI"):
    bmi = weight_kg / (height_cm / 100) ** 2
    st.write(f"{name}, your BMI is {bmi:.1f}")
    if bmi < 18.5:
        category, tip = "Underweight", "Add healthy calories: nuts, milk, eggs."
        st.warning(f"{name}, your BMI is {bmi:.1f}: {category}")
    elif bmi < 25:
        category, tip = "Normal", "Great! Keep up the activity and balanced food."
        st.success(f"{name}, your BMI is {bmi:.1f}: {category}")
        st.balloons()
    elif bmi < 30:
        category, tip = "Overweight", "Try a 30-minute walk every day."
        st.warning(f"{name}, your BMI is {bmi:.1f}: {category}")
    else:
        category, tip = "Obese", "Talk to a doctor about a healthy plan."
        st.error(f"{name}, your BMI is {bmi:.1f}: {category}")
    m1, m2 = st.columns(2)
    m1.metric("BMI", f"{bmi:.1f}")
    m2.metric("Category", category)
    st.info(f"💡 Tip: {tip}")
if "count" not in st.session_state:
    st.session_state.count = 0
if st.button("Add 1"):
    st.session_state.count += 1
st.write("Count:", st.session_state.count)
