from setuptools import setup, find_packages

setup(
    name="taskflow",
    version="0.1.0",
    description="Dummy task management app used as a documentation fixture.",
    author="Demo",
    packages=find_packages(),
    install_requires=["colorama>=0.4.6", "python-dateutil>=2.8.0"],
    python_requires=">=3.9",
    entry_points={"console_scripts": ["taskflow=main:main"]},
)
